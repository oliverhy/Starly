//! Decode only supported in-memory images. A temporary message-only window
//! owns the pasted DIB. Restore the clipboard only if the user has not copied
//! something else in the meantime; reject formats we cannot restore safely.
use super::*;
use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use std::ptr::{null, null_mut};
use windows::Win32::{
    Graphics::Imaging::*,
    System::Com::{CoCreateInstance, CLSCTX_INPROC_SERVER},
};
use windows_sys::Win32::{
    Foundation::{GetLastError, GlobalFree, SetLastError, ERROR_SUCCESS, HGLOBAL},
    System::{
        DataExchange::*,
        Memory::{GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock, GMEM_MOVEABLE},
    },
};
const CF_DIB: u32 = 8;
const CLIP: &str = "系统剪贴板正忙或内容无法无损还原；未粘贴，请使用原生队列";
const IMAGE: &str = "无法在电脑解码该图片，请换用 PNG 或 JPG";
fn bitmap(raw: &[u8]) -> R<Vec<u8>> {
    if raw.len() > 6 * 1024 * 1024
        || !(raw.starts_with(b"\x89PNG\r\n\x1a\n")
            || raw.starts_with(b"\xff\xd8\xff")
            || raw.starts_with(b"GIF87a")
            || raw.starts_with(b"GIF89a")
            || raw.starts_with(b"RIFF") && raw.get(8..12) == Some(&b"WEBP"[..]))
    {
        return Err(IMAGE);
    }
    unsafe {
        let factory: IWICImagingFactory =
            CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER)
                .map_err(|_| IMAGE)?;
        let stream = factory.CreateStream().map_err(|_| IMAGE)?;
        stream.InitializeFromMemory(raw).map_err(|_| IMAGE)?;
        let decoder = factory
            .CreateDecoderFromStream(&stream, null(), WICDecodeMetadataCacheOnDemand)
            .map_err(|_| IMAGE)?;
        let frame = decoder.GetFrame(0).map_err(|_| IMAGE)?;
        let (mut w, mut h) = (0, 0);
        frame.GetSize(&mut w, &mut h).map_err(|_| IMAGE)?;
        if w == 0 || h == 0 || w > 16384 || h > 16384 || w * h > 25_000_000 {
            return Err(IMAGE);
        }
        let converter = factory.CreateFormatConverter().map_err(|_| IMAGE)?;
        converter
            .Initialize(
                &frame,
                &GUID_WICPixelFormat32bppBGRA,
                WICBitmapDitherTypeNone,
                None,
                0.0,
                WICBitmapPaletteTypeCustom,
            )
            .map_err(|_| IMAGE)?;
        let length = w * h * 4;
        let mut dib = vec![0u8; 40 + length as usize];
        for (o, n) in [
            (0, 40),
            (4, w),
            (8, (-(h as i32)) as u32),
            (12, 1 | (32 << 16)),
            (20, length),
        ] {
            dib[o..o + 4].copy_from_slice(&n.to_le_bytes())
        }
        converter
            .CopyPixels(null(), w * 4, &mut dib[40..])
            .map_err(|_| IMAGE)?;
        Ok(dib)
    }
}
struct Block(HGLOBAL);
impl Drop for Block {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe {
                GlobalFree(self.0);
            }
        }
    }
}
impl Block {
    fn new(bytes: &[u8]) -> R<Self> {
        unsafe {
            let b = Self(GlobalAlloc(GMEM_MOVEABLE, bytes.len()));
            if b.0.is_null() {
                return Err(CLIP);
            }
            let dst = GlobalLock(b.0);
            if dst.is_null() {
                return Err(CLIP);
            }
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), dst.cast(), bytes.len());
            GlobalUnlock(b.0);
            Ok(b)
        }
    }
    fn transfer(&mut self, fmt: u32) -> R<()> {
        if unsafe { SetClipboardData(fmt, self.0) }.is_null() {
            return Err(CLIP);
        }
        self.0 = null_mut();
        Ok(())
    }
}
struct Owner(HWND);
impl Drop for Owner {
    fn drop(&mut self) {
        unsafe {
            DestroyWindow(self.0);
        }
    }
}
impl Owner {
    fn new() -> R<Self> {
        let class: Vec<u16> = "STATIC\0".encode_utf16().collect();
        let hwnd = unsafe {
            CreateWindowExW(
                WS_EX_NOACTIVATE,
                class.as_ptr(),
                null(),
                0,
                0,
                0,
                0,
                0,
                HWND_MESSAGE,
                null_mut(),
                null_mut(),
                null(),
            )
        };
        if hwnd.is_null() {
            return Err(CLIP);
        }
        Ok(Self(hwnd))
    }
    fn open(&self) -> R<Opened> {
        for _ in 0..5 {
            if unsafe { OpenClipboard(self.0) } != 0 {
                return Ok(Opened);
            }
            sleep(Duration::from_millis(20));
        }
        Err(CLIP)
    }
}
struct Opened;
impl Drop for Opened {
    fn drop(&mut self) {
        unsafe {
            CloseClipboard();
        }
    }
}
impl Opened {
    fn capture(&self) -> R<Vec<(u32, Block)>> {
        unsafe {
            let mut saved = Vec::new();
            let mut total = 0usize;
            let mut format = 0;
            loop {
                SetLastError(ERROR_SUCCESS);
                format = EnumClipboardFormats(format);
                if format == 0 {
                    // A failed enumeration is not an empty clipboard. Never
                    // replace user data if even one format cannot be read.
                    if GetLastError() != ERROR_SUCCESS {
                        return Err(CLIP);
                    }
                    break;
                }
                if saved.len() >= 64 {
                    return Err(CLIP);
                }
                // Windows synthesizes these formats automatically from Unicode
                // or DIB. Reject private non-HGLOBAL and GDI object handles.
                if format == 2 && IsClipboardFormatAvailable(CF_DIB) != 0
                    || matches!(format, 1 | 7) && IsClipboardFormatAvailable(13) != 0
                {
                    continue;
                }
                if matches!(format, 2 | 3 | 9 | 14 | 0x80..=0x3ff) {
                    return Err(CLIP);
                }
                let handle = GetClipboardData(format);
                if handle.is_null() {
                    return Err(CLIP);
                }
                let bytes = GlobalSize(handle);
                total = total.saturating_add(bytes);
                if bytes == 0 || total > 32 * 1024 * 1024 {
                    return Err(CLIP);
                }
                let p = GlobalLock(handle);
                if p.is_null() {
                    return Err(CLIP);
                }
                let b = Block::new(std::slice::from_raw_parts(p.cast::<u8>(), bytes));
                GlobalUnlock(handle);
                saved.push((format, b?));
            }
            Ok(saved)
        }
    }
    fn restore(&self, items: &mut [(u32, Block)]) -> R<()> {
        if unsafe { EmptyClipboard() } == 0 {
            return Err(CLIP);
        }
        let mut outcome = Ok(());
        for (fmt, b) in items {
            if let Err(e) = b.transfer(*fmt) {
                outcome = Err(e)
            }
        }
        outcome
    }
}
pub(super) fn paste(target: Target, url: &str) -> R<()> {
    let (_, data) = url.split_once(',').ok_or(IMAGE)?;
    let raw = B64.decode(data).map_err(|_| IMAGE)?;
    let mut image = Block::new(&bitmap(&raw)?)?;
    let owner = Owner::new()?;
    target.check()?;
    let mut original;
    {
        let current = owner.open()?;
        original = current.capture()?;
        target.check()?;
        if unsafe { EmptyClipboard() } == 0 {
            return Err(CLIP);
        }
        if let Err(e) = image.transfer(CF_DIB) {
            current.restore(&mut original)?;
            return Err(e);
        }
    }
    let sequence = unsafe { GetClipboardSequenceNumber() };
    let sent = if sequence != 0 && unsafe { GetClipboardOwner() } == owner.0 {
        target.shortcut(b'V' as u16, 0x2f, true)
    } else {
        Err(CLIP)
    };
    sleep(Duration::from_millis(550));
    let current = owner.open()?;
    if unsafe { GetClipboardSequenceNumber() } != sequence
        || unsafe { GetClipboardOwner() } != owner.0
    {
        return Err(CLIP);
    }
    current.restore(&mut original)?;
    sent
}
