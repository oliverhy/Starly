//! One direct HTTP/1 connection per call. The TCP endpoint is always a typed
//! IPv4 loopback address. No URL fetcher, proxy, redirects or automatic retry.
use crate::{field, json, Error, Result, AUTH, FRAME_LIMIT, OFFLINE, UNSUPPORTED, V, VERSION};
use http_body_util::{BodyExt, Full, Limited};
use hyper::{
    body::Bytes,
    client::conn::http1,
    header::{CONNECTION, CONTENT_TYPE, COOKIE, HOST, LOCATION, SET_COOKIE},
    HeaderMap, Request,
};
use hyper_util::rt::TokioIo;
use regex::Regex;
use std::{
    net::{Ipv4Addr, SocketAddrV4},
    sync::LazyLock,
    time::Duration,
};
use tokio::{net::TcpStream, time::timeout};
use uuid::Uuid;
use zeroize::Zeroizing;

pub fn parse(launch: &str) -> Result<(u16, Zeroizing<String>)> {
    const INVALID: &str = "invalid-local-link";
    if launch.len() > 2048 {
        return Err(INVALID.into());
    }
    static LINK: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^(?i-u:(?:dsh web:\s*)?http://(?:127\.0\.0\.1|localhost)):([0-9]{1,5})/?\?token=([a-zA-Z0-9_-]{18,256})$").unwrap()
    });
    let caps = LINK.captures(launch.trim()).ok_or(INVALID)?;
    let port = caps[1]
        .parse::<u16>()
        .ok()
        .filter(|p| *p >= 1024)
        .ok_or(INVALID)?;
    Ok((port, Zeroizing::new(caps[2].to_owned())))
}
pub fn address(port: u16) -> SocketAddrV4 {
    SocketAddrV4::new(Ipv4Addr::LOCALHOST, port)
}
struct Runner(tokio::task::JoinHandle<()>);
impl Drop for Runner {
    fn drop(&mut self) {
        self.0.abort()
    }
}
async fn request(
    port: u16,
    path: &str,
    cookie: &str,
    body: Option<Vec<u8>>,
    writing: bool,
) -> Result<(u16, HeaderMap, Bytes)> {
    let once = async {
        let socket = TcpStream::connect(address(port))
            .await
            .map_err(|_| OFFLINE)?;
        let (mut tx, connection) = http1::Builder::new()
            .max_buf_size(64 * 1024)
            .handshake(TokioIo::new(socket))
            .await
            .map_err(|_| OFFLINE)?;
        let _run = Runner(tokio::spawn(async move {
            let _ = connection.await;
        }));
        let mut req = Request::builder()
            .uri(path)
            .method(if body.is_some() { "POST" } else { "GET" })
            .header(HOST, address(port).to_string())
            .header(CONNECTION, "close");
        if !cookie.is_empty() {
            req = req.header(COOKIE, cookie)
        }
        if body.is_some() {
            req = req.header(CONTENT_TYPE, "application/json")
        }
        let req = req
            .body(Full::new(Bytes::from(body.unwrap_or_default())))
            .map_err(|_| UNSUPPORTED)?;
        let resp = tx
            .send_request(req)
            .await
            .map_err(|_| Error::uncertain(OFFLINE, writing))?;
        let (parts, body) = resp.into_parts();
        let content = if parts.status.as_u16() == 200 {
            Limited::new(body, FRAME_LIMIT)
                .collect()
                .await
                .map_err(|err| {
                    Error::uncertain(
                        if err.is::<http_body_util::LengthLimitError>() {
                            "response-too-large"
                        } else {
                            OFFLINE
                        },
                        writing,
                    )
                })?
                .to_bytes()
        } else {
            Bytes::new()
        };
        Ok((parts.status.as_u16(), parts.headers, content))
    };
    timeout(Duration::from_secs(8), once)
        .await
        .map_err(|_| Error::uncertain(OFFLINE, writing))?
}
pub async fn authorize(port: u16, token: &str) -> Result<Zeroizing<String>> {
    let path = Zeroizing::new(format!("/connect?token={token}&interactions=none"));
    let (code, headers, _) = request(port, &path, "", None, false).await?;
    if code != 302 {
        return Err(if matches!(code, 400 | 401 | 403) {
            AUTH
        } else {
            VERSION
        }
        .into());
    }
    let expected = format!("http://{}/api/remote.mux", address(port));
    let location = headers
        .get(LOCATION)
        .and_then(|v| v.to_str().ok())
        .ok_or(VERSION)?;
    if headers.get_all(LOCATION).iter().count() != 1
        || !(location == "/api/remote.mux" || location == "api/remote.mux" || location == expected)
    {
        return Err(VERSION.into());
    }
    if headers.get_all(SET_COOKIE).iter().count() != 1 {
        return Err(VERSION.into());
    }
    let cookie = headers
        .get(SET_COOKIE)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.split(';').next())
        .ok_or(VERSION)?
        .trim();
    let (name, value) = cookie.split_once('=').ok_or(VERSION)?;
    if cookie.len() > 4096
        || name.is_empty()
        || value.is_empty()
        || !name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
        || !value
            .bytes()
            .all(|b| b.is_ascii_graphic() && !matches!(b, b';' | b',' | b'\\'))
    {
        return Err(VERSION.into());
    }
    Ok(Zeroizing::new(cookie.to_string()))
}
pub async fn call(port: u16, cookie: &str, method: &str, args: V) -> Result<V> {
    if !matches!(
        method,
        "session/list"
            | "session/events"
            | "session/projections"
            | "session/prompt"
            | "session/state"
    ) {
        return Err(UNSUPPORTED.into());
    }
    let writing = method == "session/prompt";
    let id = Uuid::new_v4().to_string();
    let body = json!({"type":"client-request","rpcId":id,"method":method,"payload":{"args":args}});
    let encoded = serde_json::to_vec(&body).map_err(|_| UNSUPPORTED)?;
    let (code, _, raw) = request(
        port,
        &format!("/api/{method}"),
        cookie,
        Some(encoded),
        writing,
    )
    .await?;
    if matches!(code, 401 | 403) {
        return Err(AUTH.into());
    }
    if code != 200 {
        return Err(Error::uncertain(OFFLINE, writing));
    }
    let invalid = || Error::uncertain(UNSUPPORTED, writing);
    let mut reply: V = serde_json::from_slice(&raw).map_err(|_| invalid())?;
    if reply["type"] != "server-response" || reply["rpcId"] != id {
        return Err(invalid());
    }
    let result = reply
        .get_mut("result")
        .filter(|v| v.is_object())
        .ok_or_else(invalid)?;
    match result.get("ok").and_then(V::as_bool) {
        Some(true) => Ok(result["value"].take()),
        Some(false) => {
            let code = field(&result["error"], "code");
            let code = if code.is_empty() {
                "harness-rejected"
            } else {
                code
            };
            Err(Error::uncertain(
                code,
                writing && matches!(code, "gateway/internal" | "gateway/cancelled"),
            ))
        }
        None => Err(invalid()),
    }
}
