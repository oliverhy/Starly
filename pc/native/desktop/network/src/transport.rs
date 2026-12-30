//! Direct WSS transport. No proxy discovery, redirects, insecure fallback,
//! machine-wide certificate changes, or credential-bearing query strings.
use crate::{Duration, Res, FRAME};
#[cfg(all(test, feature = "interop"))]
mod interop;
use socket2::{Domain, Protocol, Socket, Type};
use std::{
    net::{Ipv4Addr, SocketAddrV4},
    os::windows::io::AsRawSocket,
    sync::Arc,
};
use tokio::{
    io::{AsyncRead, AsyncWrite},
    net::TcpStream,
    time::timeout,
};
use tokio_rustls::{
    rustls::{self, pki_types::ServerName, ClientConfig, RootCertStore},
    TlsConnector,
};
use tokio_tungstenite::{
    client_async_with_config,
    tungstenite::{http::Uri, protocol::WebSocketConfig},
    WebSocketStream,
};
use windows_sys::Win32::Networking::WinSock::{setsockopt, SOL_SOCKET, SO_EXCLUSIVEADDRUSE};

pub(crate) trait Duplex: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> Duplex for T {}
pub(crate) type Ws = WebSocketStream<Box<dyn Duplex>>;

pub(crate) fn bounds() -> WebSocketConfig {
    WebSocketConfig::default()
        .max_message_size(Some(FRAME))
        .max_frame_size(Some(FRAME))
}

pub(crate) fn bind(port: u16, loopback: bool, tcp: bool) -> Res<Socket> {
    let (kind, protocol) = if tcp {
        (Type::STREAM, Protocol::TCP)
    } else {
        (Type::DGRAM, Protocol::UDP)
    };
    let socket =
        Socket::new(Domain::IPV4, kind, Some(protocol)).map_err(|_| "无法创建本机网络通道")?;
    let on: i32 = 1;
    // SAFETY: socket is open and on lives for the duration of the call.
    if unsafe {
        setsockopt(
            socket.as_raw_socket() as _,
            SOL_SOCKET,
            SO_EXCLUSIVEADDRUSE,
            (&on as *const i32).cast(),
            std::mem::size_of_val(&on) as i32,
        )
    } != 0
    {
        return Err("无法独占原端口".into());
    }
    let ip = if loopback {
        Ipv4Addr::LOCALHOST
    } else {
        Ipv4Addr::UNSPECIFIED
    };
    socket
        .bind(&SocketAddrV4::new(ip, port).into())
        .map_err(|_| "原端口已占用")?;
    socket
        .set_nonblocking(true)
        .map_err(|_| "无法设置网络模式")?;
    Ok(socket)
}

pub fn normalize_gateway_url(raw: &str) -> Res<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Ok(String::new());
    }
    if trimmed.len() > 512
        || trimmed.contains(['#', '?', '@', '\\'])
        || trimmed.chars().any(char::is_whitespace)
    {
        return Err("服务器地址格式错误".into());
    }
    let full = if !trimmed.contains("://") {
        format!("wss://{}", trimmed)
    } else {
        trimmed.to_owned()
    };
    let uri = full.parse::<Uri>().map_err(|_| "服务器地址错误")?;
    let scheme = uri.scheme_str().unwrap_or("").to_ascii_lowercase();
    if !matches!(scheme.as_str(), "ws" | "wss") {
        return Err("服务器必须使用 wss://".into());
    }
    let host = uri.host().ok_or("服务器地址缺少主机")?;
    let plain = host.trim_start_matches('[').trim_end_matches(']');
    ServerName::try_from(plain.to_owned()).map_err(|_| "服务器域名错误")?;
    if scheme == "ws" && !matches!(plain, "127.0.0.1" | "::1" | "localhost") {
        return Err("公网只能使用 wss://".into());
    }
    if !matches!(uri.path(), "" | "/" | "/ws" | "/ws/") {
        return Err("网关路径必须是 /ws".into());
    }
    let port = match uri.port_u16() {
        Some(n) if n > 0 => format!(":{n}"),
        None if uri.authority().is_some_and(|s| s.as_str() == host) => String::new(),
        _ => return Err("网关端口无效".into()),
    };
    Ok(format!(
        "{}://{}{}/ws",
        scheme,
        host.to_ascii_lowercase(),
        port
    ))
}

pub(crate) struct Endpoint {
    url: String,
    host: String,
    port: u16,
    tls: Option<TlsConnector>,
}
impl Endpoint {
    pub(crate) async fn parse(input: &str, local_only: bool) -> Res<Self> {
        let normalized = normalize_gateway_url(input)?;
        let uri = normalized
            .parse::<Uri>()
            .map_err(|_| "服务器地址格式错误")?;
        let host = uri
            .host()
            .ok_or("服务器地址缺少主机")?
            .trim_start_matches('[')
            .trim_end_matches(']')
            .to_owned();
        let local = matches!(host.as_str(), "127.0.0.1" | "::1");
        if local_only && !local {
            return Err("隔离模式禁止连接外部网关".into());
        }
        let tls = if normalized.starts_with("wss://") {
            let roots = tokio::task::spawn_blocking(|| {
                let mut roots = RootCertStore::empty();
                roots.add_parsable_certificates(rustls_native_certs::load_native_certs().certs);
                roots
            })
            .await
            .map_err(|_| "读取 Windows 证书失败")?;
            Some(Self::tls(roots)?)
        } else if local_only && local {
            None
        } else {
            return Err("公网必须使用 WSS".into());
        };
        let port = uri
            .port_u16()
            .unwrap_or(if tls.is_some() { 443 } else { 80 });
        Ok(Self {
            url: normalized,
            host,
            port,
            tls,
        })
    }
    fn tls(roots: RootCertStore) -> Res<TlsConnector> {
        if roots.is_empty() {
            return Err("没有可信任的根证书".into());
        }
        let cfg =
            ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
                .with_safe_default_protocol_versions()
                .map_err(|_| "TLS 版本错误")?
                .with_root_certificates(roots)
                .with_no_client_auth();
        Ok(TlsConnector::from(Arc::new(cfg)))
    }
    pub(crate) async fn open(&self) -> Res<Ws> {
        timeout(Duration::from_secs(10), async {
            let tcp = TcpStream::connect((self.host.as_str(), self.port))
                .await
                .map_err(|_| "公网服务器连接失败")?;
            let _ = tcp.set_nodelay(true);
            let channel: Box<dyn Duplex> = if let Some(connector) = &self.tls {
                let name =
                    ServerName::try_from(self.host.clone()).map_err(|_| "公网服务器域名错误")?;
                Box::new(
                    connector
                        .connect(name, tcp)
                        .await
                        .map_err(|_| "公网证书或 TLS 验证失败")?,
                )
            } else {
                Box::new(tcp)
            };
            let (ws, _) = client_async_with_config(self.url.as_str(), channel, Some(bounds()))
                .await
                .map_err(|_| "公网协议协商失败")?;
            Ok(ws)
        })
        .await
        .map_err(|_| "公网连接超时")?
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn url_validation() {
        assert_eq!(
            normalize_gateway_url("EXAMPLE.test:443").unwrap(),
            "wss://example.test:443/ws"
        );
        assert_eq!(
            normalize_gateway_url("wss://127.0.0.1:123/ws/").unwrap(),
            "wss://127.0.0.1:123/ws"
        );
        for bad in [
            "https://example.test",
            "ws://example.test/ws",
            "wss://ex:0/ws",
            "wss://ex:99999/ws",
            "wss://ex?token=abc",
            "wss://ex/other",
            "wss://user@ex/ws",
            "wss://ex:xxx/",
            "wss://ex#fragment",
        ] {
            assert!(normalize_gateway_url(bad).is_err(), "{bad}");
        }
    }
    #[tokio::test]
    async fn loopback_fence() {
        assert!(Endpoint::parse("wss://example.test/ws", true)
            .await
            .is_err());
        assert!(Endpoint::parse("ws://127.0.0.1:4444/ws", false)
            .await
            .is_err());
        assert!(Endpoint::parse("ws://127.0.0.1:4444/ws", true)
            .await
            .is_ok());
    }
    #[test]
    fn exclusive_tcp_and_udp() {
        for tcp in [false, true] {
            let socket = bind(0, true, tcp).unwrap();
            let port = socket.local_addr().unwrap().as_socket().unwrap().port();
            assert!(bind(port, true, tcp).is_err());
        }
    }
}
