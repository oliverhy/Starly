//! Independent compatibility test with the previous release sources.
//! No Python code, certificates, or fixture identities enter production.
use super::*;
use crate::{
    crypto::{self, Session},
    field, json, protect_secret, unprotect_secret, V,
};
use base64::{engine::general_purpose::STANDARD, Engine};
use futures_util::{SinkExt, StreamExt};
use std::{
    io::Write,
    process::{Command, Stdio},
};
use tokio::net::TcpListener;
use tokio_rustls::rustls::{
    pki_types::{CertificateDer, PrivatePkcs8KeyDer},
    ServerConfig,
};
use tokio_rustls::TlsAcceptor;
use tokio_tungstenite::{accept_async, tungstenite::Message};
fn legacy(request: V) -> V {
    let root = tempfile::tempdir().unwrap();
    let script = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/compare.py");
    let mut child = Command::new("python")
        .args(["-E", "-B"])
        .arg(script)
        .current_dir(root.path())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(&serde_json::to_vec(&request).unwrap())
        .unwrap();
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success(), "legacy fixture failed");
    serde_json::from_slice(&out.stdout).unwrap()
}
#[test]
fn legacy_gateway_crypto_and_dpapi() {
    let (key, public) = crypto::identity().unwrap();
    let first =
        legacy(json!({"public":public,"wrapped":protect_secret("隔离 Starly 123").unwrap()}));
    assert_eq!(
        unprotect_secret(field(&first, "dpapi")).unwrap(),
        "旧版临时"
    );
    assert_eq!(crypto::fingerprint(&public).unwrap(), first["fingerprint"]);
    let cipher = Session::new(
        "bridge-a",
        &crypto::private(&key).unwrap(),
        "phone-b",
        field(&first, "phonePublic"),
        "isolated-pair",
    )
    .unwrap();
    let (event, counter) = cipher.open(&first["sealed"], 0).unwrap();
    assert_eq!(counter, 1);
    assert_eq!(event, json!({"type":"ping","text":"中文 ✓"}));
    let response = cipher
        .seal(&json!({"type":"pong","text":"中文 ✓"}), 128)
        .unwrap();
    let last =
        legacy(json!({"public":public,"phonePrivate":first["phonePrivate"],"response":response}));
    assert_eq!(last, json!({"ok":true}));
}

#[tokio::test]
async fn loopback_wss_checks_ip_and_issuer() {
    // A short-lived CA and localhost certificate exist only in memory.
    let v = legacy(json!({"tls":true}));
    let bytes = |k| STANDARD.decode(field(&v, k)).unwrap();
    let ca = CertificateDer::from(bytes("ca"));
    let cert = CertificateDer::from(bytes("cert"));
    let private = PrivatePkcs8KeyDer::from(bytes("key"));
    let server =
        ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_no_client_auth()
            .with_single_cert(vec![cert], private.into())
            .unwrap();
    let acceptor = TlsAcceptor::from(Arc::new(server));
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    let serve = tokio::spawn(async move {
        for ok in [false, true] {
            let (tcp, addr) = listener.accept().await.unwrap();
            assert!(addr.ip().is_loopback());
            let result = acceptor.accept(tcp).await;
            if !ok {
                assert!(result.is_err());
                continue;
            }
            let mut socket = accept_async(result.unwrap()).await.unwrap();
            socket.send(Message::text("synthetic")).await.unwrap();
        }
    });
    for good in [false, true] {
        let mut roots = RootCertStore::empty();
        roots
            .add(if good {
                ca.clone()
            } else {
                CertificateDer::from(bytes("other"))
            })
            .unwrap();
        let endpoint = Endpoint {
            url: format!("wss://127.0.0.1:{port}/ws"),
            host: "127.0.0.1".into(),
            port,
            tls: Some(Endpoint::tls(roots).unwrap()),
        };
        let result = endpoint.open().await;
        if good {
            let mut socket = result.unwrap();
            assert_eq!(
                socket.next().await.unwrap().unwrap(),
                Message::text("synthetic")
            );
        } else {
            assert!(result.is_err());
        }
    }
    serve.await.unwrap();
}
