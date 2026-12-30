//! Gateway client transport. No redirects, proxy autodiscovery or TLS exceptions.
//! A test root, if supplied, is only usable with a loopback endpoint.
use crate::{
    rpc::{Socket, FRAME},
    Result,
};
use std::{net::IpAddr, sync::Arc, time::Duration};
use tokio::net::TcpStream;
use tokio_rustls::{
    rustls::{
        pki_types::{CertificateDer, ServerName},
        ClientConfig, RootCertStore,
    },
    TlsConnector,
};
use tokio_tungstenite::{
    client_async_with_config,
    tungstenite::{http::Uri, protocol::WebSocketConfig},
};
pub struct Endpoint {
    pub url: String,
    host: String,
    port: u16,
    connector: TlsConnector,
}
fn parse(raw: &str) -> Result<(String, u16)> {
    if raw.len() > 512 || raw.contains(['#', '?', '@', '\\']) || !raw.starts_with("wss://") {
        return Err("invalid wss URL");
    }
    let uri = raw.parse::<Uri>().map_err(|_| "gateway address")?;
    if uri.path() != "/ws" {
        return Err("expected gateway /ws");
    }
    let host = uri.host().ok_or("gateway host")?;
    let authority = uri.authority().ok_or("gateway host")?.as_str();
    let port = match uri.port_u16() {
        Some(n) if n > 0 => n,
        None if authority == host => 443,
        _ => return Err("gateway port"),
    };
    let host = host
        .trim_start_matches('[')
        .trim_end_matches(']')
        .to_string();
    ServerName::try_from(host.clone()).map_err(|_| "gateway host")?;
    Ok((host, port))
}

impl Endpoint {
    /// Lab build always enforces loopback even with system trust.
    pub fn lab(raw: &str, test_root: Option<Vec<u8>>) -> Result<Self> {
        let (host, port) = parse(raw)?;
        if host.parse::<IpAddr>().is_err() || host != "127.0.0.1" || port < 10240 {
            return Err("isolated endpoint required");
        }
        let mut roots = RootCertStore::empty();
        if let Some(der) = test_root {
            if der.len() > 16384 {
                return Err("invalid test CA");
            }
            roots
                .add(CertificateDer::from(der))
                .map_err(|_| "invalid test CA")?;
        } else {
            let certs = rustls_native_certs::load_native_certs();
            roots.add_parsable_certificates(certs.certs);
            if roots.is_empty() {
                return Err("no trusted roots");
            }
        }
        let config = ClientConfig::builder()
            .with_root_certificates(roots)
            .with_no_client_auth();
        Ok(Self {
            url: raw.to_string(),
            host,
            port,
            connector: Arc::new(config).into(),
        })
    }
    pub async fn open(&self) -> Result<Socket> {
        tokio::time::timeout(Duration::from_secs(6), async {
            let dns = ServerName::try_from(self.host.clone()).map_err(|_| "gateway host")?;
            let tcp = TcpStream::connect((self.host.as_str(), self.port))
                .await
                .map_err(|_| "gateway offline")?;
            let _ = tcp.set_nodelay(true);
            let tls = self
                .connector
                .connect(dns, tcp)
                .await
                .map_err(|_| "gateway TLS")?;
            let bounds = WebSocketConfig::default()
                .max_message_size(Some(FRAME))
                .max_frame_size(Some(FRAME));
            let stream: crate::rpc::Wire = Box::new(tls);
            let (ws, _) = client_async_with_config(&self.url[..], stream, Some(bounds))
                .await
                .map_err(|_| "gateway handshake")?;
            Ok(ws)
        })
        .await
        .map_err(|_| "WSS timeout")?
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn urls() {
        assert_eq!(
            parse("wss://example.test/ws"),
            Ok(("example.test".into(), 443))
        );
        assert_eq!(
            parse("wss://127.0.0.1:34567/ws"),
            Ok(("127.0.0.1".into(), 34567))
        );
        for raw in [
            "ws://127.0.0.1/ws",
            "wss://foo:0/ws",
            "wss://u@x/ws",
            "wss://x/y",
            "wss://x/ws?a",
            "wss://x/ws#x",
            "wss://x:99999/ws",
        ] {
            assert!(parse(raw).is_err(), "{raw}");
        }
        assert!(Endpoint::lab("wss://example.test/ws", None).is_err());
    }
}
