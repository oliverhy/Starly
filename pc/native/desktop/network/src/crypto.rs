//! Windows DPAPI and Starly E2EE v2. Wire-compatible with pc/secret_store.py
//! and pc/gateway_crypto.py. Legacy v1 is never accepted for device keys.
use crate::{field, now, random, Res, V};
use aes_gcm::{
    aead::{Aead, Payload},
    Aes256Gcm, KeyInit, Nonce,
};
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::ptr::{null, null_mut};
use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};
use x25519_dalek::{PublicKey, StaticSecret};
use zeroize::{Zeroize, Zeroizing};

const X509: &[u8] = b"\x30\x2a\x30\x05\x06\x03\x2b\x65\x6e\x03\x21\x00";
const PKCS8: &[u8] = b"\x30\x2e\x02\x01\x00\x30\x05\x06\x03\x2b\x65\x6e\x04\x22\x04\x20";
const LIMIT: usize = 64 * 1024 * 1024;

fn dpapi(input: &[u8], wrap: bool) -> Res<Zeroizing<Vec<u8>>> {
    if input.len() > LIMIT {
        return Err("Windows 密文过长".into());
    }
    let blob = |data: &[u8]| CRYPT_INTEGER_BLOB {
        cbData: data.len() as u32,
        pbData: data.as_ptr().cast_mut(),
    };
    let data = blob(input);
    let entropy = blob(b"StarlyBridge-DPAPI-v1");
    let mut out = CRYPT_INTEGER_BLOB::default();
    // SAFETY: input slices live through the call; Windows allocates the result
    // with LocalAlloc. Its mutable slice is wiped before the matching LocalFree.
    unsafe {
        let ok = if wrap {
            CryptProtectData(
                &data,
                windows_sys::w!("StarlyBridge"),
                &entropy,
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )
        } else {
            CryptUnprotectData(
                &data,
                null_mut(),
                &entropy,
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )
        };
        if ok == 0 || out.pbData.is_null() {
            return Err("当前 Windows 用户无法处理受保护数据".into());
        }
        let raw = std::slice::from_raw_parts_mut(out.pbData, out.cbData as usize);
        let result = Zeroizing::new(raw.to_vec());
        raw.zeroize();
        LocalFree(out.pbData.cast());
        Ok(result)
    }
}

pub fn protect_secret(value: &str) -> Res<String> {
    Ok(B64.encode(dpapi(value.as_bytes(), true)?.as_slice()))
}
pub fn unprotect_secret(value: &str) -> Res<String> {
    if value.is_empty() || value.len() > LIMIT * 4 / 3 + 4 {
        return Err("密文格式错误".into());
    }
    let data = B64.decode(value).map_err(|_| "密文格式错误")?;
    std::str::from_utf8(&dpapi(&data, false)?)
        .map(String::from)
        .map_err(|_| "密文内容错误".into())
}

pub(crate) fn public(raw: &str) -> Res<PublicKey> {
    let data = B64.decode(raw).map_err(|_| "设备公钥格式错误")?;
    let key: [u8; 32] = data
        .strip_prefix(X509)
        .and_then(|x| x.try_into().ok())
        .ok_or("设备公钥类型错误")?;
    Ok(PublicKey::from(key))
}
pub(crate) fn fingerprint(key: &str) -> Res<String> {
    let data = public(key)?;
    let digest = Sha256::new()
        .chain_update(X509)
        .chain_update(data.as_bytes())
        .finalize();
    Ok(digest[..8]
        .chunks_exact(2)
        .map(hex::encode_upper)
        .collect::<Vec<_>>()
        .join(" "))
}
pub(crate) fn private(encoded: &str) -> Res<StaticSecret> {
    let data = Zeroizing::new(B64.decode(encoded).map_err(|_| "设备凭据格式错误")?);
    let key: [u8; 32] = data
        .strip_prefix(PKCS8)
        .and_then(|x| x.try_into().ok())
        .ok_or("设备凭据类型错误")?;
    Ok(StaticSecret::from(key))
}
pub(crate) fn public_of(key: &StaticSecret) -> String {
    B64.encode([X509, PublicKey::from(key).as_bytes()].concat())
}
pub(crate) fn identity() -> Res<(Zeroizing<String>, String)> {
    let key = StaticSecret::from(random::<32>()?);
    let der = Zeroizing::new([PKCS8, key.as_bytes()].concat());
    Ok((Zeroizing::new(B64.encode(der.as_slice())), public_of(&key)))
}

/// A session never changes its pairing ID, peer or key. A changed pin must not
/// continue through an old Session even if the old connection is still alive.
pub(crate) struct Session {
    own: String,
    peer: String,
    pair: String,
    pub(crate) pin: String,
    cipher: Aes256Gcm,
}
impl Session {
    pub(crate) fn new(
        own: &str,
        private: &StaticSecret,
        peer: &str,
        pin: &str,
        pair: &str,
    ) -> Res<Self> {
        if own.is_empty() || peer.is_empty() || pair.is_empty() {
            return Err("公网设备身份缺失".into());
        }
        let remote = public(pin)?;
        let shared = private.diffie_hellman(&remote);
        if !shared.was_contributory() {
            return Err("设备公钥无效".into());
        }
        let mut key = Sha256::new()
            .chain_update(b"starly-e2ee-v2\0")
            .chain_update(pair.as_bytes())
            .chain_update(b"\0")
            .chain_update(shared.as_bytes())
            .finalize();
        let cipher = Aes256Gcm::new(&key);
        key.as_mut_slice().zeroize();
        Ok(Self {
            own: own.into(),
            peer: peer.into(),
            pair: pair.into(),
            pin: pin.into(),
            cipher,
        })
    }
    fn aad(&self, id: &str, counter: u64, time: u64) -> String {
        format!("starly|{}|{}|{}|{}", self.pair, id, counter, time)
    }
    pub(crate) fn seal(&self, payload: &V, counter: u64) -> Res<V> {
        if !payload.is_object() || counter == 0 {
            return Err("公网封包格式错误".into());
        }
        let nonce = random::<12>()?;
        let ts = now();
        let plain = Zeroizing::new(serde_json::to_vec(payload).map_err(|_| "公网消息序列化失败")?);
        if plain.len() > crate::FRAME * 3 / 4 {
            return Err("公网响应超过传输上限".into());
        }
        let sealed = self
            .cipher
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &plain,
                    aad: self.aad(&self.own, counter, ts).as_bytes(),
                },
            )
            .map_err(|_| "公网封包失败")?;
        let (body, tag) = sealed.split_at(sealed.len() - 16);
        Ok(
            json!({"type":"e2ee","version":2,"senderDeviceId":self.own,"counter":counter,"timestamp":ts,
                  "nonce":B64.encode(nonce),"ciphertext":B64.encode(body),"tag":B64.encode(tag)}),
        )
    }
    pub(crate) fn open(&self, envelope: &V, previous: u64) -> Result<(V, u64), &'static str> {
        if envelope["type"] != "e2ee" {
            return Err("UnencryptedPayloadError");
        }
        if envelope["version"] != 2 {
            return Err("DowngradeMessageError");
        }
        if field(envelope, "senderDeviceId") != self.peer {
            return Err("MessageIdentityError");
        }
        let counter = envelope["counter"].as_u64().ok_or("ValueError")?;
        let ts = envelope["timestamp"].as_u64().ok_or("ValueError")?;
        if counter <= previous {
            return Err("ReplayMessageError");
        }
        if ts.abs_diff(now()) > 48 * 3600 {
            return Err("ExpiredMessageError");
        }
        let bytes = |k: &str| B64.decode(field(envelope, k)).map_err(|_| "ValueError");
        let nonce = bytes("nonce")?;
        let tag = bytes("tag")?;
        if nonce.len() != 12 || tag.len() != 16 {
            return Err("ValueError");
        }
        let mut sealed = bytes("ciphertext")?;
        sealed.extend_from_slice(&tag);
        let data = Zeroizing::new(
            self.cipher
                .decrypt(
                    Nonce::from_slice(&nonce),
                    Payload {
                        msg: &sealed,
                        aad: self.aad(&self.peer, counter, ts).as_bytes(),
                    },
                )
                .map_err(|_| "InvalidTag")?,
        );
        let packet: V = serde_json::from_slice(&data).map_err(|_| "ValueError")?;
        if !packet.is_object() {
            return Err("ValueError");
        }
        Ok((packet, counter))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn dpapi_roundtrip() {
        for text in ["", "测试😀\0字段", "hello"] {
            let sealed = protect_secret(text).unwrap();
            assert_ne!(sealed, text);
            assert_eq!(unprotect_secret(&sealed).unwrap(), text);
        }
        assert!(unprotect_secret("AAAA").is_err());
    }
    #[test]
    fn local_e2ee_roundtrip() {
        let (a, x) = identity().unwrap();
        let (b, y) = identity().unwrap();
        assert_eq!(public_of(&private(&a).unwrap()), x);
        let left = Session::new("bridge", &private(&a).unwrap(), "phone", &y, "pair").unwrap();
        let right = Session::new("phone", &private(&b).unwrap(), "bridge", &x, "pair").unwrap();
        let packet = json!({"text":"回复，测试🌠"});
        let mut wire = left.seal(&packet, 42).unwrap();
        assert_eq!(right.open(&wire, 0), Ok((packet, 42)));
        assert_eq!(right.open(&wire, 42), Err("ReplayMessageError"));
        wire["senderDeviceId"] = json!("unknown-device");
        assert_eq!(right.open(&wire, 0), Err("MessageIdentityError"));
    }
}
