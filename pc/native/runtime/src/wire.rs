//! RFC6455 data plane. No socket handles, reconnects, credentials or writes
//! to the network from here. The host delivers ordered bytes after upgrade.
use crate::{data, response, Result};
use std::io::{self, Read, Write};
use tungstenite::{
    protocol::{
        frame::{
            coding::{Data, OpCode},
            CloseFrame, Frame,
        },
        Role, WebSocketConfig, WebSocketContext,
    },
    Error, Message,
};

const MAX: usize = 17 * 1024 * 1024;
const OUTBOUND: u8 = 255;
const OVERSIZE: u8 = 254;
const INVALID: u8 = 253;

struct Batch<'a> {
    bytes: &'a [u8],
    replies: Vec<u8>,
}
impl Read for Batch<'_> {
    fn read(&mut self, dst: &mut [u8]) -> io::Result<usize> {
        if self.bytes.is_empty() {
            Err(io::ErrorKind::WouldBlock.into())
        } else {
            self.bytes.read(dst)
        }
    }
}
impl Write for Batch<'_> {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.replies.extend_from_slice(data);
        Ok(data.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

pub struct Wire {
    ws: WebSocketContext,
    max: usize,
    failed: bool,
}
fn event(out: &mut Vec<u8>, code: u8, bytes: &[u8]) {
    out.push(code);
    out.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
    out.extend_from_slice(bytes);
}
impl Wire {
    fn new(client: bool, max: usize) -> Self {
        let cfg = WebSocketConfig::default()
            .read_buffer_size(8192)
            .write_buffer_size(0)
            .max_message_size(Some(max))
            .max_frame_size(Some(max));
        let role = if client { Role::Client } else { Role::Server };
        Self {
            ws: WebSocketContext::new(role, Some(cfg)),
            max,
            failed: false,
        }
    }
    fn read(&mut self, bytes: &[u8]) -> Result<Vec<u8>> {
        if self.failed || bytes.len() > 256 * 1024 {
            return Err("wire not active");
        }
        let mut batch = Batch {
            bytes,
            replies: Vec::new(),
        };
        let mut out = Vec::new();
        loop {
            match self.ws.read(&mut batch) {
                Ok(Message::Text(msg)) => event(&mut out, 1, msg.as_bytes()),
                Ok(Message::Binary(msg)) => event(&mut out, 2, &msg),
                Ok(Message::Ping(_)) => {} // auto-pong is flushed by next read
                Ok(Message::Pong(p)) => event(&mut out, 10, &p),
                Ok(Message::Close(info)) => {
                    let _ = self.ws.flush(&mut batch);
                    let mut close = Vec::new();
                    if let Some(frame) = info {
                        close.extend_from_slice(&u16::from(frame.code).to_be_bytes());
                        close.extend_from_slice(frame.reason.as_bytes());
                    }
                    event(&mut out, 8, &close);
                    self.failed = true;
                    break;
                }
                Err(Error::Io(err)) if err.kind() == io::ErrorKind::WouldBlock => break,
                Err(Error::Capacity(_)) => {
                    self.failed = true;
                    event(&mut out, OVERSIZE, &[]);
                    break;
                }
                _ => {
                    self.failed = true;
                    event(&mut out, INVALID, &[]);
                    break;
                }
            }
            if out.len() > 2 * MAX {
                return Err("batch limit");
            }
        }
        if !batch.replies.is_empty() {
            event(&mut out, OUTBOUND, &batch.replies);
        }
        Ok(out)
    }
    fn write(&mut self, code: u8, final_frame: bool, bytes: &[u8]) -> Result<Vec<u8>> {
        if self.failed
            || bytes.len() > self.max
            || (code >= 8 && (!final_frame || bytes.len() > 125))
        {
            return Err("invalid send");
        }
        let message = match code {
            0..=2 => {
                let opcode = match code {
                    0 => Data::Continue,
                    1 => Data::Text,
                    _ => Data::Binary,
                };
                Message::Frame(Frame::message(
                    bytes.to_vec(),
                    OpCode::Data(opcode),
                    final_frame,
                ))
            }
            8 if bytes.len() >= 2 => Message::Close(Some(CloseFrame {
                code: u16::from_be_bytes([bytes[0], bytes[1]]).into(),
                reason: std::str::from_utf8(&bytes[2..])
                    .map_err(|_| "bad close")?
                    .into(),
            })),
            9 => Message::Ping(bytes.to_vec().into()),
            10 => Message::Pong(bytes.to_vec().into()),
            _ => return Err("invalid opcode"),
        };
        let mut batch = Batch {
            bytes: &[],
            replies: Vec::new(),
        };
        self.ws
            .write(&mut batch, message)
            .map_err(|_| "wire closed")?;
        // A server may have closed after flushing the last close response.
        if self.ws.flush(&mut batch).is_err() && code != 8 {
            return Err("wire flush");
        }
        Ok(batch.replies)
    }
}

#[no_mangle]
pub extern "C" fn starly_wire_new(client: u8, max: usize) -> *mut Wire {
    if !(125..=MAX).contains(&max) {
        return std::ptr::null_mut();
    }
    Box::into_raw(Box::new(Wire::new(client != 0, max)))
}
/// # Safety
/// One owner per upgraded stream. Calls serialized. Bytes live throughout
/// the call; result length writable. A null result retires the entire stream.
#[no_mangle]
pub unsafe extern "C" fn starly_wire(
    wire: *mut Wire,
    code: u8,
    fin: u8,
    p: *const u8,
    n: usize,
    out: *mut usize,
) -> *mut u8 {
    unsafe {
        response(out, || {
            let wire = wire.as_mut().ok_or("missing wire")?;
            let bytes = data(p, n)?;
            if code == 255 {
                wire.read(bytes)
            } else {
                wire.write(code, fin != 0, bytes)
            }
        })
    }
}
/// # Safety
/// Only for a live handle with no active calls, exactly once.
#[no_mangle]
pub unsafe extern "C" fn starly_wire_close(wire: *mut Wire) {
    if !wire.is_null() {
        unsafe { drop(Box::from_raw(wire)) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn fragments_ping_and_tcp_splits() {
        let mut c = Wire::new(true, 1024);
        let mut s = Wire::new(false, 1024);
        let mut raw = c.write(1, false, b"ab").unwrap();
        raw.extend(c.write(9, true, b"p").unwrap());
        raw.extend(c.write(0, true, b"cd").unwrap());
        for split in 0..raw.len() {
            let mut x = Wire::new(false, 1024);
            let mut replies = x.read(&raw[..split]).unwrap();
            replies.extend(x.read(&raw[split..]).unwrap());
            assert!(replies.windows(9).any(|w| w == b"\x01\x04\0\0\0abcd"));
            assert!(replies.windows(3).any(|w| w == b"\x8a\x01p"));
        }
        assert_eq!(s.read(b"\x81\x01a").unwrap(), [INVALID, 0, 0, 0, 0]); // missing client mask
        assert!(s.read(&raw).is_err());
    }
    #[test]
    fn aggregate_limit_and_close() {
        let mut c = Wire::new(true, 125);
        let mut s = Wire::new(false, 125);
        let mut raw = c.write(1, false, &[65; 120]).unwrap();
        raw.extend(c.write(0, true, &[65; 12]).unwrap());
        assert_eq!(s.read(&raw).unwrap()[0], OVERSIZE);
        let mut fresh = Wire::new(false, 125);
        let close = fresh.write(8, true, &4001u16.to_be_bytes()).unwrap();
        assert_eq!(&c.read(&close).unwrap()[..7], b"\x08\x02\0\0\0\x0f\xa1");
    }
}
