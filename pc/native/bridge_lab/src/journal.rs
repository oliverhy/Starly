//! Private, single-writer lab journal. Only changed rows are appended. Image
//! bytes are stored once. Never open the production queue or fall back to empty
//! state after an interrupted or unauthenticated write.
use crate::{queue::Entry, Result};
use aes_gcm::{
    aead::{Aead, Payload},
    Aes256Gcm, KeyInit, Nonce,
};
use std::{
    fs::{File, OpenOptions},
    io::{BufReader, Read, Write},
    path::Path,
};
use zeroize::Zeroizing;
const MAX: u64 = 96 * 1024 * 1024;
pub struct Journal {
    file: File,
    cipher: Aes256Gcm,
    offset: u64,
}
fn aad(offset: u64) -> String {
    format!("starly-rust-queue-lab-v1:{offset}")
}
impl Journal {
    pub fn open(folder: &Path, key: &[u8; 32]) -> Result<(Self, Vec<Entry>)> {
        let path = folder.join("lab-queue.v1");
        if path.is_symlink() {
            return Err("journal link");
        }
        let file = OpenOptions::new()
            .read(true)
            .append(true)
            .create(true)
            .open(path)
            .map_err(|_| "journal unavailable")?;
        file.try_lock().map_err(|_| "lab already open")?;
        let len = file.metadata().map_err(|_| "journal metadata")?.len();
        if len > MAX {
            return Err("journal full");
        }
        let cipher = Aes256Gcm::new(key.into());
        let mut offset = 0;
        let mut rows: Vec<Entry> = Vec::new();
        let mut reader = BufReader::new(&file);
        while offset < len {
            let mut header = [0; 16];
            reader
                .read_exact(&mut header)
                .map_err(|_| "truncated journal")?;
            let size = u32::from_le_bytes(header[..4].try_into().unwrap()) as usize;
            if !(16..=18 * 1024 * 1024).contains(&size) {
                return Err("journal size");
            }
            let mut bytes = vec![0; size];
            reader
                .read_exact(&mut bytes)
                .map_err(|_| "truncated journal")?;
            let plain = Zeroizing::new(
                cipher
                    .decrypt(
                        Nonce::from_slice(&header[4..]),
                        Payload {
                            msg: &bytes,
                            aad: aad(offset).as_bytes(),
                        },
                    )
                    .map_err(|_| "invalid journal key or data")?,
            );
            let mut row: Entry =
                serde_json::from_slice(&plain).map_err(|_| "invalid journal data")?;
            if let Some(old) = rows.iter_mut().find(|x| x.id == row.id) {
                if row.thread != old.thread
                    || row.fingerprint != old.fingerprint
                    || !row.images.is_empty()
                {
                    return Err("invalid update");
                }
                row.images = std::mem::take(&mut old.images);
                *old = row;
            } else {
                if rows.len() >= 1024 {
                    return Err("journal limit");
                }
                rows.push(row);
            }
            offset += 16 + size as u64;
        }
        drop(reader);
        Ok((
            Self {
                file,
                cipher,
                offset,
            },
            rows,
        ))
    }
    pub fn commit(&mut self, row: &mut Entry, initial: bool) -> Result<()> {
        let images = if initial {
            None
        } else {
            Some(std::mem::take(&mut row.images))
        };
        let raw = serde_json::to_vec(&row);
        if let Some(data) = images {
            row.images = data;
        }
        let plain = Zeroizing::new(raw.map_err(|_| "queue serialization")?);
        let mut nonce = [0; 12];
        getrandom::getrandom(&mut nonce).map_err(|_| "rng")?;
        let sealed = self
            .cipher
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &plain,
                    aad: aad(self.offset).as_bytes(),
                },
            )
            .map_err(|_| "journal protection")?;
        let next = self.offset + 16 + sealed.len() as u64;
        if next > MAX || sealed.len() > 18 * 1024 * 1024 {
            return Err("journal limit");
        }
        self.file
            .write_all(&(sealed.len() as u32).to_le_bytes())
            .and_then(|_| self.file.write_all(&nonce))
            .and_then(|_| self.file.write_all(&sealed))
            .and_then(|_| self.file.sync_data())
            .map_err(|_| "journal write failed")?;
        self.offset = next;
        Ok(())
    }
}
