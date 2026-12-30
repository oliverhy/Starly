//! Only the existing unique local Codex renderer is eligible. No launch,
//! target creation, navigation, activation, debugger redirection or draft
//! replacement. Page selectors adapted from mCodex (MIT; see
//! docs/THIRD_PARTY_MCODEX_LICENSE.txt), identical to the former adapter.
use super::*;
use futures_util::{SinkExt, StreamExt};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
    time::{sleep, timeout},
};
use tokio_tungstenite::{
    client_async_with_config,
    tungstenite::{protocol::WebSocketConfig, Message},
    WebSocketStream,
};

const COMPOSER: &str = include_str!("composer.js");
const STREAM: &str = include_str!("stream.js");
const SETTINGS: &str = include_str!("settings.js");
const UNAVAILABLE: &str = "未连接 Codex 本机调试通道；请先按说明启用 CDP";
const AMBIGUOUS: &str = "无法唯一确认 Codex 主页面，请关闭多余窗口后重试";
const STAGED: &str = "桌面连接中断，请先检查输入框中是否留下草稿，再决定如何处理";
const CLICKED: &str = "可能已点击发送，但未确认结果；请先检查桌面任务，勿直接重试";

fn reason(code: &str) -> &'static str {
    match code {
        "thread" => "请先在电脑端手动打开同一个任务；Starly 不会自动切换桌面任务",
        "composer" => "无法唯一确认桌面输入框，请检查 Codex 页面",
        "draft" => "桌面输入框已有草稿或附件；为保护内容，未发送",
        "busy" => "电脑端任务仍在执行，请稍后重试",
        "dialog" => "电脑端有弹窗，请先处理后重试",
        "model" => "手机和电脑当前模型不一致或无法确认，请先在电脑上调整",
        "effort" => "手机和电脑当前推理强度不一致或无法确认，请先在电脑上调整",
        "permission" => "手机和电脑当前权限不一致或无法确认，请先在电脑上调整",
        "tier" => "手机和电脑当前速度设置不一致或无法确认，请先在电脑上调整",
        "staged" => "无法确认桌面输入是否完整，请检查电脑草稿后再决定如何处理",
        "changed" => "桌面草稿或任务发生变化，已停止发送；请检查电脑输入框",
        "image" => "无法确认桌面图片附件，已停止发送；请检查电脑输入框",
        "send" => "无法唯一确认桌面发送按钮，请检查电脑输入框",
        _ => "无法唯一确认桌面输入框，请检查 Codex 页面",
    }
}
fn target(list: &V, port: u16) -> R<String> {
    let mut pages = list.as_array().ok_or(AMBIGUOUS)?.iter().filter(|r| {
        r["type"] == "page"
            && field(r, "url")
                .strip_prefix("app://-/index.html")
                .is_some_and(|suffix| suffix.is_empty() || suffix.starts_with(['?', '#']))
    });
    let first = pages.next().ok_or(AMBIGUOUS)?;
    if pages.next().is_some() {
        return Err(AMBIGUOUS);
    }
    let url = field(first, "webSocketDebuggerUrl");
    let path = url
        .strip_prefix(&format!("ws://127.0.0.1:{port}/devtools/page/"))
        .ok_or(UNAVAILABLE)?;
    if path.is_empty()
        || path.len() > 256
        || !path
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
    {
        return Err(UNAVAILABLE);
    }
    Ok(url.to_owned())
}
fn port() -> R<u16> {
    let value = std::env::var("STARLY_CODEX_CDP_PORT").unwrap_or_else(|_| "9222".into());
    value
        .trim()
        .parse::<u16>()
        .ok()
        .filter(|n| *n != 0)
        .ok_or(UNAVAILABLE)
}
async fn discover(port: u16) -> R<String> {
    // No proxy autodiscovery, redirects or host resolution. Both HTTP and
    // websocket transports are bound by code to the same loopback port.
    let mut sock = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, port))
        .await
        .map_err(|_| UNAVAILABLE)?;
    let line =
        format!("GET /json/list HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
    sock.write_all(line.as_bytes())
        .await
        .map_err(|_| UNAVAILABLE)?;
    let mut raw = Vec::new();
    sock.take(1024 * 1024 + 1)
        .read_to_end(&mut raw)
        .await
        .map_err(|_| UNAVAILABLE)?;
    let split = raw
        .windows(4)
        .position(|c| c == b"\r\n\r\n")
        .ok_or(UNAVAILABLE)?;
    if raw.len() > 1024 * 1024
        || split > 32768
        || !raw.starts_with(b"HTTP/1.1 200 ") && !raw.starts_with(b"HTTP/1.0 200 ")
    {
        return Err(UNAVAILABLE);
    }
    let v = serde_json::from_slice(&raw[split + 4..]).map_err(|_| UNAVAILABLE)?;
    target(&v, port)
}
struct Page {
    wire: WebSocketStream<TcpStream>,
    n: u64,
}
impl Page {
    async fn attach(port: u16, max: usize) -> R<Self> {
        let url = discover(port).await?;
        let pipe = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, port))
            .await
            .map_err(|_| UNAVAILABLE)?;
        let cfg = WebSocketConfig::default()
            .max_frame_size(Some(max))
            .max_message_size(Some(max));
        let (wire, _) = client_async_with_config(url, pipe, Some(cfg))
            .await
            .map_err(|_| UNAVAILABLE)?;
        Ok(Self { wire, n: 0 })
    }
    async fn eval(&mut self, script: &'static str, p: &V) -> R<V> {
        timeout(Duration::from_secs(5),async{
            self.n+=1;
            let expression=format!("({script})({p})");
            let message=json!({"id":self.n,"method":"Runtime.evaluate","params":{"expression":expression,"returnByValue":true,"awaitPromise":true}});
            self.wire.send(Message::Text(message.to_string().into())).await.map_err(|_|UNAVAILABLE)?;
            while let Some(Ok(frame))=self.wire.next().await{
                let Message::Text(data)=frame else{continue};
                let mut packet:V=serde_json::from_str(&data).map_err(|_|UNAVAILABLE)?;
                if packet["id"]!=self.n{continue}
                if packet.get("error").is_some()||packet["result"].get("exceptionDetails").is_some(){return Err(UNAVAILABLE)}
                return packet.pointer_mut("/result/result/value").map(V::take).ok_or(UNAVAILABLE)
            }
            Err(UNAVAILABLE)
        }).await.unwrap_or(Err(UNAVAILABLE))
    }
}
impl Backend {
    async fn read_page(&self, t: &str, script: &'static str, max: usize) -> Result<V, String> {
        if self.closed() || !uuid(t) {
            return Err(INVALID.into());
        }
        timeout(Duration::from_secs(3), async {
            let mut page = Page::attach(port()?, max).await?;
            page.eval(script, &json!({"threadId":t})).await
        })
        .await
        .unwrap_or(Err(UNAVAILABLE))
        .map_err(str::to_owned)
    }
    pub async fn read_stream(&self, t: &str) -> Result<String, String> {
        self.read_page(t, STREAM, 2 * 1024 * 1024)
            .await?
            .as_str()
            .map(str::to_owned)
            .ok_or_else(|| UNAVAILABLE.into())
    }
    pub async fn read_settings(&self, t: &str) -> Result<V, String> {
        let settings = self.read_page(t, SETTINGS, 64 * 1024).await?;
        if settings.is_object() {
            Ok(settings)
        } else {
            Err(UNAVAILABLE.into())
        }
    }
}
/// Ok only after the composer clears. Final delivery and the exact turn are
/// verified separately from Codex history; a lost click acknowledgement is
/// never an invitation to resend.
pub(super) async fn send(item: &V) -> std::result::Result<(), (bool, &'static str)> {
    let port = port().map_err(|e| (false, e))?;
    send_via(item, port).await
}
async fn send_via(item: &V, port: u16) -> std::result::Result<(), (bool, &'static str)> {
    let mut page = timeout(Duration::from_secs(4), Page::attach(port, 16 * 1024 * 1024))
        .await
        .unwrap_or(Err(UNAVAILABLE))
        .map_err(|e| (false, e))?;
    let n = item["images"].as_array().map(Vec::len).unwrap_or(0);
    let mut params = json!({"threadId":item["threadId"],"text":item["text"],"model":item["model"],
        "effort":item["effort"],"permission":item["permissionMode"],"tier":item["serviceTier"],"hasImage":n>0,"imageCount":n});
    for action in ["preflight", "stage", "ready", "submit", "confirmed"] {
        params["action"] = action.into();
        if action == "stage" && n > 0 {
            params["imageData"] = item["images"].clone();
        }
        let budget = match action {
            "ready" if n > 0 => 32,
            "confirmed" => 20,
            _ => 1,
        };
        for i in 0..budget {
            if action == "confirmed" || i > 0 {
                sleep(Duration::from_millis(250)).await
            }
            let clicked = matches!(action, "submit" | "confirmed");
            let response = page.eval(COMPOSER, &params).await.map_err(|_| {
                if clicked {
                    (true, CLICKED)
                } else if action == "preflight" {
                    (false, UNAVAILABLE)
                } else {
                    (false, STAGED)
                }
            })?;
            if response["ok"] == true {
                break;
            }
            let code = field(&response, "code");
            if action == "confirmed" {
                if i + 1 == budget {
                    return Err((true, CLICKED));
                }
            } else if action != "ready" || code != "image" || i + 1 == budget {
                return Err((false, reason(code)));
            }
        }
        if action == "stage" {
            params.as_object_mut().unwrap().remove("imageData");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    async fn synthetic(reject: &'static str) -> (u16, tokio::task::JoinHandle<Vec<String>>) {
        let listener = tokio::net::TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0))
            .await
            .unwrap();
        let port = listener.local_addr().unwrap().port();
        let job = tokio::spawn(async move {
            let (mut http, _) = listener.accept().await.unwrap();
            let mut buf = Vec::new();
            while !buf.ends_with(b"\r\n\r\n") {
                buf.push(http.read_u8().await.unwrap())
            }
            assert!(buf.starts_with(b"GET /json/list "));
            let body = json!([{"type":"page","url":"app://-/index.html","webSocketDebuggerUrl":format!("ws://127.0.0.1:{port}/devtools/page/fixture")}]);
            http.write_all(
                format!("HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{body}").as_bytes(),
            )
            .await
            .unwrap();
            drop(http);
            let (ws, _) = listener.accept().await.unwrap();
            let mut conn = tokio_tungstenite::accept_async(ws).await.unwrap();
            let mut calls = Vec::new();
            while let Some(Ok(Message::Text(body))) = conn.next().await {
                let req: V = serde_json::from_str(&body).unwrap();
                assert_eq!(req["method"], "Runtime.evaluate");
                let expr = field(&req["params"], "expression");
                let data = expr
                    .strip_prefix(&format!("({COMPOSER})("))
                    .unwrap()
                    .strip_suffix(')')
                    .unwrap();
                let p: V = serde_json::from_str(data).unwrap();
                let action = field(&p, "action");
                assert_eq!(p["text"], "staged test");
                assert_eq!(p.get("imageData").is_some(), action == "stage");
                calls.push(action.to_owned());
                if reject == "lost" && action == "submit" {
                    break;
                }
                let value = if action == reject {
                    json!({"ok":false,"code":"draft"})
                } else {
                    json!({"ok":true})
                };
                conn.send(Message::Text(
                    json!({"method":"Runtime.consoleAPICalled"})
                        .to_string()
                        .into(),
                ))
                .await
                .unwrap();
                conn.send(Message::Text(
                    json!({"id":req["id"],"result":{"result":{"value":value}}})
                        .to_string()
                        .into(),
                ))
                .await
                .unwrap();
            }
            calls
        });
        (port, job)
    }
    #[tokio::test]
    async fn cdp_loopback_preflight_blocks_drafts_and_submit_is_single_shot() {
        let p = json!({"threadId":"11111111-2222-3333-4444-555555555555","text":"staged test","images":["fixture1","fixture2"]});
        for (reject, should_click) in [
            ("preflight", false),
            ("stage", false),
            ("lost", true),
            ("", true),
        ] {
            let (port, server) = synthetic(reject).await;
            let result = send_via(&p, port).await;
            let calls = timeout(Duration::from_secs(4), server)
                .await
                .unwrap()
                .unwrap();
            assert_eq!(
                calls.iter().filter(|v| *v == "submit").count(),
                usize::from(should_click)
            );
            if reject.is_empty() {
                assert!(result.is_ok());
                assert_eq!(
                    calls,
                    ["preflight", "stage", "ready", "submit", "confirmed"]
                );
            } else {
                assert_eq!(result.unwrap_err().0, reject == "lost");
                if reject == "preflight" {
                    assert_eq!(calls, ["preflight"])
                }
            }
        }
    }
    #[test]
    fn unique_matching_loopback_target_only() {
        let good = json!({"type":"page","url":"app://-/index.html?x","webSocketDebuggerUrl":"ws://127.0.0.1:9222/devtools/page/abc"});
        assert!(target(&json!([good]), 9222).is_ok());
        assert!(target(&json!([good, good]), 9222).is_err());
        for url in [
            "ws://localhost:9222/devtools/page/a",
            "ws://127.0.0.1:9000/devtools/page/a",
            "ws://127.0.0.1:9222/devtools/page/abc?x",
            "ws://127.0.0.1:9222@remote/devtools/page/a",
            "ws://127.0.0.1:9222/devtools/page/../abc",
        ] {
            let mut page = good.clone();
            page["webSocketDebuggerUrl"] = url.into();
            assert!(target(&json!([page]), 9222).is_err());
        }
        assert!(COMPOSER.contains("if (hasDraft() || attachments()) return fail('draft')"));
        assert!(COMPOSER.contains("ids[0] !== p.threadId"));
        for script in [COMPOSER, STREAM, SETTINGS] {
            assert!(!script.contains("location.href"));
        }
    }
}
