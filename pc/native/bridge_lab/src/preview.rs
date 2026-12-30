//! Isolated, optional worker: bounded bytes in, JPEG out. No user paths,
//! URLs, network source resolver, application settings or remote commands.
use std::{
    io::{self, Read, Write},
    ptr,
    time::Instant,
};
use windows::{
    core::{Interface, GUID},
    Win32::{
        Foundation::HGLOBAL,
        Graphics::Imaging::*,
        Media::MediaFoundation::*,
        System::{
            Com::{StructuredStorage::*, *},
            Variant::VT_I8,
        },
    },
};
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const MIB: usize = 1024 * 1024;
struct Frame {
    width: u32,
    height: u32,
    data: Vec<u8>,
}
struct Com;
impl Drop for Com {
    fn drop(&mut self) {
        unsafe { CoUninitialize() }
    }
}
struct Mf;
impl Drop for Mf {
    fn drop(&mut self) {
        unsafe {
            let _ = MFShutdown();
        }
    }
}

fn check(w: u32, h: u32) -> Result<()> {
    if w == 0 || h == 0 || w > 16384 || h > 16384 || u64::from(w) * u64::from(h) > 16_000_000 {
        return Err("invalid size".into());
    }
    Ok(())
}

fn memory_stream(bytes: &[u8]) -> Result<IStream> {
    // OLE owns the copied bytes (video decode may read after returning).
    unsafe {
        let stream = CreateStreamOnHGlobal(HGLOBAL::default(), true)?;
        let mut written = 0;
        stream
            .Write(
                bytes.as_ptr().cast(),
                bytes.len().try_into()?,
                Some(&mut written),
            )
            .ok()?;
        if written as usize != bytes.len() {
            return Err("short write".into());
        }
        stream.Seek(0, STREAM_SEEK_SET, None)?;
        Ok(stream)
    }
}
fn scale(factory: &IWICImagingFactory, source: &IWICBitmapSource, max: u32) -> Result<Frame> {
    unsafe {
        let (mut w, mut h) = (0, 0);
        source.GetSize(&mut w, &mut h)?;
        check(w, h)?;
        let longest = w.max(h).max(max);
        let width = (w * max / longest).max(1);
        let height = (h * max / longest).max(1);
        let scaler = factory.CreateBitmapScaler()?;
        scaler.Initialize(source, width, height, WICBitmapInterpolationModeFant)?;
        let conv = factory.CreateFormatConverter()?;
        conv.Initialize(
            &scaler,
            &GUID_WICPixelFormat24bppBGR,
            WICBitmapDitherTypeNone,
            None,
            0.,
            WICBitmapPaletteTypeCustom,
        )?;
        let mut data = vec![0; (width * height * 3) as usize];
        conv.CopyPixels(ptr::null(), 3 * width, &mut data)?;
        Ok(Frame {
            width,
            height,
            data,
        })
    }
}

fn jpeg(factory: &IWICImagingFactory, frames: &[Frame]) -> Result<Vec<u8>> {
    if frames.is_empty() || frames.len() > 4 {
        return Err("empty contact sheet".into());
    }
    let w = frames.iter().map(|f| f.width).max().unwrap() as usize;
    let h = frames.iter().map(|f| f.height).max().unwrap() as usize;
    let width = w * frames.len().min(2);
    let height = h * frames.len().div_ceil(2);
    let mut data = vec![0; 3 * width * height];
    for (i, frame) in frames.iter().enumerate() {
        for (y, row) in frame
            .data
            .chunks_exact(3 * frame.width as usize)
            .enumerate()
        {
            let start = 3 * ((i / 2 * h + y) * width + i % 2 * w);
            data[start..start + row.len()].copy_from_slice(row);
        }
    }
    unsafe {
        let target = CreateStreamOnHGlobal(HGLOBAL::default(), true)?;
        let encoder = factory.CreateEncoder(&GUID_ContainerFormatJpeg, ptr::null())?;
        encoder.Initialize(&target, WICBitmapEncoderNoCache)?;
        let mut slot = None;
        encoder.CreateNewFrame(&mut slot, ptr::null_mut())?;
        let dest = slot.ok_or("encoder unavailable")?;
        dest.Initialize(None)?;
        dest.SetSize(width as u32, height as u32)?;
        let mut fmt = GUID_WICPixelFormat24bppBGR;
        dest.SetPixelFormat(&mut fmt)?;
        if fmt != GUID_WICPixelFormat24bppBGR {
            return Err("wrong pixel format".into());
        }
        dest.WritePixels(height as u32, (3 * width) as u32, &data)?;
        dest.Commit()?;
        encoder.Commit()?;
        let mut len = 0;
        target.Seek(0, STREAM_SEEK_END, Some(&mut len))?;
        if len == 0 || len > 5 * 1024 * 1024 {
            return Err("invalid output size".into());
        }
        target.Seek(0, STREAM_SEEK_SET, None)?;
        let mut out = vec![0; len as usize];
        let mut read = 0;
        target
            .Read(out.as_mut_ptr().cast(), len as u32, Some(&mut read))
            .ok()?;
        if u64::from(read) != len {
            return Err("short jpeg".into());
        }
        Ok(out)
    }
}

fn dimensions(t: &IMFMediaType) -> Result<(u32, u32)> {
    let size = unsafe { t.GetUINT64(&MF_MT_FRAME_SIZE)? };
    let dims = ((size >> 32) as u32, size as u32);
    check(dims.0, dims.1)?;
    Ok(dims)
}

fn video_frame(
    factory: &IWICImagingFactory,
    sample: IMFSample,
    kind: &IMFMediaType,
    native: (u32, u32),
    max: u32,
) -> Result<Frame> {
    let (w, h) = dimensions(kind)?;
    unsafe {
        if kind.GetGUID(&MF_MT_SUBTYPE)? != MFVideoFormat_RGB32 {
            return Err("unexpected format".into());
        }
        let stride = kind.GetUINT32(&MF_MT_DEFAULT_STRIDE).unwrap_or(w * 4) as i32;
        let pitch = stride.unsigned_abs();
        if pitch < w * 4 || pitch > w * 4 + 4096 {
            return Err("bad stride".into());
        }
        let buf = sample.ConvertToContiguousBuffer()?;
        let (mut ptr, mut length) = (ptr::null_mut(), 0);
        buf.Lock(&mut ptr, None, Some(&mut length))?;
        let required = u64::from(pitch) * u64::from(h);
        if ptr.is_null() || required > u64::from(length) {
            buf.Unlock()?;
            return Err("short frame".into());
        }
        // Copy while locked, and restore top-down orientation for bottom-up RGB32.
        let mut data = std::slice::from_raw_parts(ptr, required as usize).to_vec();
        buf.Unlock()?;
        if stride < 0 {
            for y in 0..h / 2 {
                let (before, after) = data.split_at_mut(((h - y - 1) * pitch) as usize);
                before[(y * pitch) as usize..((y + 1) * pitch) as usize]
                    .swap_with_slice(&mut after[..pitch as usize]);
            }
        }
        let bitmap =
            factory.CreateBitmapFromMemory(w, h, &GUID_WICPixelFormat32bppBGR, pitch, &data)?;
        // H.264 decoders can pad e.g. 540 rows to 544. Crop in display
        // coordinates, not in the possibly bottom-up byte buffer.
        let mut area = [0u8; 16];
        let mut len = 0;
        for key in [MF_MT_MINIMUM_DISPLAY_APERTURE, MF_MT_GEOMETRIC_APERTURE] {
            if kind.GetBlob(&key, &mut area, Some(&mut len)).is_ok() && len == 16 {
                let x = u16::from_le_bytes([area[2], area[3]]) as u32;
                let y = u16::from_le_bytes([area[6], area[7]]) as u32;
                let dw = u32::from_le_bytes(area[8..12].try_into()?);
                let dh = u32::from_le_bytes(area[12..16].try_into()?);
                if dw > 0 && dh > 0 && dw <= w && dh <= h && x <= w - dw && y <= h - dh {
                    if (dw, dh) != (w, h) {
                        return scale(
                            factory,
                            &factory
                                .CreateBitmapFromSourceRect(&bitmap, x, y, dw, dh)?
                                .cast()?,
                            max,
                        );
                    }
                }
            }
        }
        if native != (w, h)
            && native.0 <= w
            && native.1 <= h
            && w - native.0 < 32
            && h - native.1 < 32
        {
            return scale(
                factory,
                &factory
                    .CreateBitmapFromSourceRect(&bitmap, 0, 0, native.0, native.1)?
                    .cast()?,
                max,
            );
        }
        scale(factory, &bitmap.cast()?, max)
    }
}

fn sample_video(factory: &IWICImagingFactory, input: &IStream, sheet: bool) -> Result<Vec<Frame>> {
    let started = Instant::now();
    let max_ms = if sheet { 5000 } else { 2000 };
    unsafe {
        MFStartup(MF_VERSION, MFSTARTUP_NOSOCKET)?;
        let _mf = Mf;
        let bytes = MFCreateMFByteStreamOnStream(input)?;
        let mut opt = None;
        MFCreateAttributes(&mut opt, 2)?;
        let opt = opt.ok_or("missing attributes")?;
        opt.SetUINT32(&MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING, 1)?;
        let reader = MFCreateSourceReaderFromByteStream(&bytes, &opt)?;
        let stream = MF_SOURCE_READER_FIRST_VIDEO_STREAM.0 as u32;
        reader.SetStreamSelection(MF_SOURCE_READER_ALL_STREAMS.0 as u32, false)?;
        reader.SetStreamSelection(stream, true)?;
        let native = dimensions(&reader.GetNativeMediaType(stream, 0)?)?;
        let kind = MFCreateMediaType()?;
        kind.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video)?;
        kind.SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_RGB32)?;
        reader.SetCurrentMediaType(stream, None, &kind)?;
        let mut frames = Vec::new();
        let duration = if sheet {
            let mut value = reader
                .GetPresentationAttribute(MF_SOURCE_READER_MEDIASOURCE.0 as u32, &MF_PD_DURATION)?;
            let dur = PropVariantToInt64(&value);
            PropVariantClear(&mut value)?;
            dur?
        } else {
            0
        };

        for part in [0, 33, 66, 93] {
            if part != 0 && duration <= 0 {
                break;
            }
            let target = duration.checked_mul(part).ok_or("bad duration")? / 100;
            if part != 0 {
                let mut pos = PROPVARIANT::default();
                let inner = &mut *pos.Anonymous.Anonymous;
                inner.vt = VT_I8;
                inner.Anonymous.hVal = target;
                reader.SetCurrentPosition(&GUID::zeroed(), &pos)?;
            }
            for _ in 0..90 {
                if started.elapsed().as_millis() >= max_ms {
                    return Err("time limit".into());
                }
                let (mut flags, mut stamp, mut sample) = (0, 0, None);
                reader.ReadSample(
                    stream,
                    0,
                    None,
                    Some(&mut flags),
                    Some(&mut stamp),
                    Some(&mut sample),
                )?;
                if flags & MF_SOURCE_READERF_ERROR.0 as u32 != 0 {
                    return Err("decoder error".into());
                }
                if flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32 != 0 {
                    break;
                }
                if let Some(frame) = sample.filter(|_| stamp >= target) {
                    frames.push(video_frame(
                        factory,
                        frame,
                        &reader.GetCurrentMediaType(stream)?,
                        native,
                        if sheet { 640 } else { 560 },
                    )?);
                    break;
                }
            }
        }
        Ok(frames)
    }
}
fn run() -> Result<()> {
    let mode = std::env::args()
        .nth(1)
        .ok_or("expected --image, --poster or --sheet")?;
    let limit = match mode.as_str() {
        "--image" => 16 * MIB,
        "--poster" => 3 * MIB,
        "--sheet" => 48 * MIB,
        _ => return Err("unknown mode".into()),
    };
    let mut data = Vec::new();
    io::stdin()
        .lock()
        .take(limit as u64 + 1)
        .read_to_end(&mut data)?;
    if data.len() < 16 || data.len() > limit {
        return Err("input size".into());
    }
    unsafe {
        CoInitializeEx(None, COINIT_MULTITHREADED).ok()?;
        let _com = Com;
        let factory: IWICImagingFactory =
            CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER)?;
        let stream = memory_stream(&data)?;
        let frames = if mode == "--image" {
            let fmt = if data.starts_with(b"\x89PNG\r\n\x1a\n") {
                GUID_ContainerFormatPng
            } else if data.starts_with(b"\xff\xd8\xff") {
                GUID_ContainerFormatJpeg
            } else {
                return Err("unsupported image".into());
            };
            let decoder = factory.CreateDecoder(&fmt, ptr::null())?;
            decoder.Initialize(&stream, WICDecodeMetadataCacheOnDemand)?;
            vec![scale(&factory, &decoder.GetFrame(0)?.cast()?, 560)?]
        } else {
            if &data[4..8] != b"ftyp" {
                return Err("unsupported container".into());
            }
            drop(data);
            sample_video(&factory, &stream, mode == "--sheet")?
        };
        io::stdout().lock().write_all(&jpeg(&factory, &frames)?)?;
    }
    Ok(())
}
fn main() {
    if let Err(e) = run() {
        eprintln!("preview unavailable: {e}");
        std::process::exit(2);
    }
}
