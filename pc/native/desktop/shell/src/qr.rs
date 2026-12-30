//! Local QR encoding only. The quiet zone remains exactly four modules and
//! all edges land on device pixels. No PNG scaling and no network QR service.
use qrcode::{Color, EcLevel, QrCode};
use zeroize::Zeroize;
pub(super) struct Matrix {
    pub n: usize,
    bits: Vec<u8>,
}
impl Matrix {
    pub(super) fn encode(input: &str) -> Option<Self> {
        if !input.is_ascii() || input.len() > 2900 || !input.starts_with("starly://") {
            return None;
        }
        let qr = QrCode::with_error_correction_level(input.as_bytes(), EcLevel::M)
            .or_else(|_| QrCode::with_error_correction_level(input.as_bytes(), EcLevel::L))
            .ok()?;
        let n = qr.width() + 8;
        let mut bits = vec![0; n * n];
        for y in 4..n - 4 {
            for x in 4..n - 4 {
                bits[y * n + x] = u8::from(qr[(x - 4, y - 4)] == Color::Dark);
            }
        }
        Some(Self { n, bits })
    }
    pub fn rows(&self) -> impl Iterator<Item = &[u8]> {
        self.bits.chunks_exact(self.n)
    }
}
impl Drop for Matrix {
    fn drop(&mut self) {
        self.bits.zeroize();
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    const LAN: &str =
        "starly://pair?host=127.0.0.1&port=8765&token=0123456789abcdefghij0123456789abcdefghij";
    const PUBLIC:&str="starly://public-pair?v=2&url=wss%3A%2F%2Fexample.invalid%3A8443%2Fws%3Fpair%3D1&session=synthetic-session-123456789&secret=synthetic-secret-abcdefghijklmnopqrstuvwxyz&expires=2000000000";
    #[test]
    fn quiet_zone_and_supported_addresses() {
        for uri in [LAN, PUBLIC] {
            let qr = Matrix::encode(uri).unwrap();
            assert!(qr.n <= 104);
            assert!(qr.rows().take(4).flatten().all(|b| *b == 0));
            assert!(qr
                .rows()
                .all(|row| row[..4].iter().chain(&row[qr.n - 4..]).all(|b| *b == 0)));
            assert_eq!(qr.rows().nth(4).unwrap()[4..11], [1; 7]);
        }
        assert!(Matrix::encode("https://example.invalid").is_none());
    }
    #[cfg(feature = "interop")]
    #[test]
    fn decode_loopback_uris_with_independent_scanner() {
        use std::{
            io::Write,
            process::{Command, Stdio},
        };
        for uri in [LAN, PUBLIC] {
            let qr = Matrix::encode(uri).unwrap();
            let mut child = Command::new("python")
                .args([
                    "-E",
                    "-B",
                    "-c",
                    r#"
import cv2,sys,numpy as np
a=np.frombuffer(sys.stdin.buffer.read(),np.uint8)
n=int(len(a)**0.5)
assert n*n==len(a)
im=(1-a.reshape(n,n))*255
scanner=cv2.QRCodeDetector()
for w in (5,8,12):
    value,_,_=scanner.detectAndDecode(np.repeat(np.repeat(im,w,0),w,1))
    if value:
        sys.stdout.write(value)
        break
"#,
                ])
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .spawn()
                .unwrap();
            child.stdin.take().unwrap().write_all(&qr.bits).unwrap();
            let out = child.wait_with_output().unwrap();
            assert!(out.status.success());
            assert_eq!(out.stdout.as_slice(), uri.as_bytes());
        }
    }
}
