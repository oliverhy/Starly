//! WIC and MF routines adapted from bridge_lab/src/preview.rs. No remote
//! URLs and no shell commands. Sources are owned memory or authorized file handles.
use std::{
    io::{Read, Seek, SeekFrom},
    ptr,
    time::{Duration, Instant},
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
        if w == 0 || h == 0 || w > 32768 || h > 32768 || w as u64 * h as u64 > 40_000_000 {
            return Err("image too large".into());
        }
        let longest = w.max(h).max(max);
        let width = (w * max / longest).max(1);
        let height = (h * max / longest).max(1);
        let scaler = factory.CreateBitmapScaler()?;
        scaler.Initialize(source, width, height, WICBitmapInterpolationModeFant)?;
        let conv = factory.CreateFormatConverter()?;
        conv.Initialize(
            &scaler,
            &GUID_WICPixelFormat32bppBGRA,
            WICBitmapDitherTypeNone,
            None,
            0.,
            WICBitmapPaletteTypeCustom,
        )?;
        let mut pixels = vec![0; (width * height * 4) as usize];
        conv.CopyPixels(ptr::null(), 4 * width, &mut pixels)?;
        let mut data = Vec::with_capacity((width * height * 3) as usize);
        for rgba in pixels.chunks_exact(4) {
            let alpha = rgba[3] as u16;
            for c in &rgba[..3] {
                data.push((255 - alpha + ((*c as u16 * alpha + 127) / 255)) as u8)
            }
        }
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

// The resource handler has a 12 s outer timeout. MF can take more than two
// seconds just to load its codecs on a busy machine. Bound local stream I/O
// and setup together, reserving time for teardown, stamp checks and JPEG.
const VIDEO_IO_BUDGET: Duration = Duration::from_secs(9);

fn decode_deadline(ready: Instant, io_end: Instant, sheet: bool) -> Instant {
    io_end.min(ready + Duration::from_secs(if sheet { 5 } else { 2 }))
}

fn sample_video(
    factory: &IWICImagingFactory,
    input: &IStream,
    sheet: bool,
    io_end: Instant,
) -> Result<Option<Vec<Frame>>> {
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
        // Only a specific decoder-not-installed result, after validating
        // the video stream and its dimensions, permits a play placeholder.
        // Corrupt/unsupported bytes and read timeouts remain errors.
        if let Err(error) = reader.SetCurrentMediaType(stream, None, &kind) {
            if !sheet && error.code() == MF_E_TOPO_CODEC_NOT_FOUND {
                return Ok(None);
            }
            return Err(error.into());
        }
        // Keep the short sampling budget, but start it only once MF has
        // actually configured its decoder. Never extend the IStream deadline.
        let decode_end = decode_deadline(Instant::now(), io_end, sheet);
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
                if Instant::now() >= decode_end {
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
        Ok(Some(frames))
    }
}

fn init() -> Result<(Com, IWICImagingFactory)> {
    unsafe {
        CoInitializeEx(None, COINIT_MULTITHREADED).ok()?;
        let com = Com;
        let factory = CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER)?;
        Ok((com, factory))
    }
}

pub struct Raster {
    pub width: u32,
    pub height: u32,
    pub bytes: Vec<u8>,
}
fn jpeg_orientation(frame: &IWICBitmapFrameDecode) -> u16 {
    // Optional EXIF/TIFF field 274. Clear even an unexpected variant type.
    unsafe {
        let Ok(metadata) = frame.GetMetadataQueryReader() else {
            return 1;
        };
        let mut field = PROPVARIANT::default();
        let orientation = metadata
            .GetMetadataByName(windows::core::w!("/app1/ifd/{ushort=274}"), &mut field)
            .and_then(|_| PropVariantToUInt16(&field))
            .unwrap_or(1);
        let _ = PropVariantClear(&mut field);
        orientation
    }
}
// Rotate the small, already scaled BGR frame; no full-resolution copy. WIC
// then writes a metadata-free JPEG, so a phone cannot apply EXIF twice.
fn orient(frame: Frame, tag: u16) -> Frame {
    if !(2..=8).contains(&tag) {
        return frame;
    }
    let (w, h) = (frame.width as usize, frame.height as usize);
    let (width, height) = if tag >= 5 { (h, w) } else { (w, h) };
    let mut data = vec![0; frame.data.len()];
    for (i, pixel) in frame.data.chunks_exact(3).enumerate() {
        let (x, y) = (i % w, i / w);
        let (a, b) = match tag {
            2 => (w - 1 - x, y),
            3 => (w - 1 - x, h - 1 - y),
            4 => (x, h - 1 - y),
            5 => (y, x),
            6 => (h - 1 - y, x),
            7 => (h - 1 - y, w - 1 - x),
            _ => (y, w - 1 - x),
        };
        let dst = (b * width + a) * 3;
        data[dst..dst + 3].copy_from_slice(pixel);
    }
    Frame {
        width: width as u32,
        height: height as u32,
        data,
    }
}
fn encode(input: &[u8], longest: u32, limit: usize) -> Result<Raster> {
    if input.len() < 8 || input.len() > 16 * MIB || longest > 2048 || longest == 0 {
        return Err("image size".into());
    }
    let format = if input.starts_with(b"\x89PNG\r\n\x1a\n") {
        GUID_ContainerFormatPng
    } else if input.starts_with(b"\xff\xd8\xff") {
        GUID_ContainerFormatJpeg
    } else if input.starts_with(b"GIF87a") || input.starts_with(b"GIF89a") {
        GUID_ContainerFormatGif
    } else if input.starts_with(b"BM") {
        GUID_ContainerFormatBmp
    } else if input.starts_with(b"RIFF") && input.get(8..12) == Some(b"WEBP") {
        GUID_ContainerFormatWebp
    } else {
        return Err("unsupported image".into());
    };
    let (_com, factory) = init()?;
    let stream = memory_stream(input)?;
    // SAFETY: COM initialized on the current worker. Container whitelist
    // excludes shell codecs, SVG and scriptable files.
    unsafe {
        let decoder = factory.CreateDecoder(&format, ptr::null())?;
        decoder.Initialize(&stream, WICDecodeMetadataCacheOnDemand)?;
        let first = decoder.GetFrame(0)?;
        let orientation = if format == GUID_ContainerFormatJpeg {
            jpeg_orientation(&first)
        } else {
            1
        };
        let original: IWICBitmapSource = first.cast()?;
        let mut target = longest;
        for _ in 0..4 {
            let picture = orient(scale(&factory, &original, target)?, orientation);
            let (width, height) = (picture.width, picture.height);
            let bytes = jpeg(&factory, &[picture])?;
            if bytes.len() <= limit {
                return Ok(Raster {
                    width,
                    height,
                    bytes,
                });
            }
            target = (target * 3 / 4).max(1);
        }
    }
    Err("thumbnail too large".into())
}
pub fn raster(bytes: &[u8], longest: u32, limit: usize) -> crate::Result<Raster> {
    encode(bytes, longest, limit).map_err(|_| "无法生成图片预览")
}
pub fn small(bytes: &[u8]) -> crate::Result<Vec<u8>> {
    raster(bytes, 192, 24 * 1024).map(|r| r.bytes)
}
const POSTER_LIMIT: usize = 256 * 1024;
fn play_placeholder() -> Frame {
    let mut data = Vec::with_capacity(480 * 240 * 3);
    for y in -120i32..120 {
        for x in -240i32..240 {
            let r2 = x * x + y * y;
            let color = if (36 * 36..=38 * 38).contains(&r2) {
                [216, 185, 184]
            } else if x >= -10 && 7 * y.abs() <= 5 * (18 - x) {
                [250, 238, 237]
            } else {
                [61, 40, 37]
            };
            data.extend_from_slice(&color);
        }
    }
    Frame {
        width: 480,
        height: 240,
        data,
    }
}
fn encode_poster(
    factory: &IWICImagingFactory,
    frames: Option<Vec<Frame>>,
    sheet: bool,
) -> Result<(Vec<u8>, bool)> {
    let placeholder = frames.is_none();
    if sheet && placeholder {
        return Err("missing video decoder".into());
    }
    let frames = frames.unwrap_or_else(|| vec![play_placeholder()]);
    let bytes = jpeg(factory, &frames)?;
    if !sheet && bytes.len() > POSTER_LIMIT {
        // Re-encode our own scaled image. Do not reopen the movie, extend
        // its byte budget, or pass an oversized JPEG to the ArkTS reader.
        return Ok((encode(&bytes, 420, POSTER_LIMIT)?.bytes, placeholder));
    }
    Ok((bytes, placeholder))
}
pub fn poster(path: &std::path::Path, sheet: bool) -> crate::Result<Vec<u8>> {
    video(path, sheet).map(|v| v.0)
}
pub fn phone_poster(path: &std::path::Path) -> crate::Result<(Vec<u8>, bool)> {
    video(path, false)
}
fn video(path: &std::path::Path, sheet: bool) -> crate::Result<(Vec<u8>, bool)> {
    fn extract(path: &std::path::Path, sheet: bool) -> Result<(Vec<u8>, bool)> {
        let mut source = crate::disk::Source::open(path)?;
        let stamp = source.stamp;
        let mut head = [0u8; 16];
        source.file.read_exact(&mut head)?;
        source.file.seek(SeekFrom::Start(0))?;
        if !(&head[4..8] == b"ftyp"
            || head.starts_with(b"\x1a\x45\xdf\xa3")
            || (head.starts_with(b"RIFF") && &head[8..12] == b"AVI "))
        {
            return Err("video format".into());
        }
        let (_com, factory) = init()?;
        let deadline = Instant::now() + VIDEO_IO_BUDGET;
        let input =
            crate::stream_file::stream(source, deadline, if sheet { 48 * MIB } else { 3 * MIB });
        let frames = sample_video(&factory, &input, sheet, deadline)?;
        if crate::disk::Source::open(path)?.stamp != stamp {
            return Err("file changed".into());
        }
        encode_poster(&factory, frames, sheet)
    }
    extract(path, sheet).map_err(|_| "视频缩略图暂不可用")
}

#[test]
fn exif_maps_all_orientations_without_mutating_the_file() {
    // Two rows of three labelled pixels. Include transpose and transverse,
    // which have identical dimensions but opposite mirrored directions.
    let cases = [
        [1, 2, 3, 4, 5, 6],
        [3, 2, 1, 6, 5, 4],
        [6, 5, 4, 3, 2, 1],
        [4, 5, 6, 1, 2, 3],
        [1, 4, 2, 5, 3, 6],
        [4, 1, 5, 2, 6, 3],
        [6, 3, 5, 2, 4, 1],
        [3, 6, 2, 5, 1, 4],
    ];
    for (index, expected) in cases.iter().enumerate() {
        let raw = Frame {
            width: 3,
            height: 2,
            data: (1..=6u8).flat_map(|n| [n; 3]).collect(),
        };
        let picture = orient(raw, index as u16 + 1);
        assert_eq!(
            picture
                .data
                .chunks_exact(3)
                .map(|p| p[0])
                .collect::<Vec<_>>(),
            *expected
        );
    }
    let (_com, factory) = init().unwrap();
    let raw = jpeg(
        &factory,
        &[Frame {
            width: 96,
            height: 64,
            data: vec![175; 96 * 64 * 3],
        }],
    )
    .unwrap();
    let app1 = b"Exif\0\0II*\0\x08\0\0\0\x01\0\x12\x01\x03\0\x01\0\0\0\x06\0\0\0\0\0\0\0";
    let mut photo = vec![255, 216, 255, 225];
    photo.extend(((app1.len() + 2) as u16).to_be_bytes());
    photo.extend_from_slice(app1);
    photo.extend_from_slice(&raw[2..]);
    let small = raster(&photo, 192, 24 * 1024).unwrap();
    assert_eq!((small.width, small.height), (64, 96));
    let reread = raster(&small.bytes, 192, 24 * 1024).unwrap();
    assert_eq!(
        (reread.width, reread.height),
        (64, 96),
        "rotation applied twice"
    );
}

#[test]
fn posters_fit_phone_budget_and_never_substitute_analysis_sheets() {
    let (_com, factory) = init().unwrap();
    let (bytes, missing) = encode_poster(&factory, None, false).unwrap();
    assert!(missing && bytes.len() <= POSTER_LIMIT && bytes.starts_with(&[255, 216]));
    assert!(encode_poster(&factory, None, true).is_err());
    assert!(encode_poster(&factory, Some(vec![]), false).is_err());
    let mut state = 17u32;
    let frame = Frame {
        width: 1024,
        height: 1024,
        data: (0..3 * 1024 * 1024)
            .map(|_| {
                state = state.wrapping_mul(1664525).wrapping_add(1013904223);
                (state >> 24) as u8
            })
            .collect(),
    };
    assert!(jpeg(&factory, std::slice::from_ref(&frame)).unwrap().len() > POSTER_LIMIT);
    let (bytes, missing) = encode_poster(&factory, Some(vec![frame]), false).unwrap();
    assert!(!missing && bytes.len() <= POSTER_LIMIT && bytes.starts_with(&[255, 216]));
}

#[test]
fn slow_mf_setup_neither_starves_the_first_sample_nor_extends_the_io_limit() {
    let start = Instant::now();
    let io_end = start + VIDEO_IO_BUDGET;
    let ready = start + Duration::from_millis(3200);
    assert_eq!(
        decode_deadline(ready, io_end, false),
        ready + Duration::from_secs(2)
    );
    assert_eq!(
        decode_deadline(ready, io_end, true),
        ready + Duration::from_secs(5)
    );
    for sheet in [false, true] {
        assert_eq!(
            decode_deadline(io_end - Duration::from_millis(50), io_end, sheet),
            io_end
        );
        assert_eq!(
            decode_deadline(io_end + Duration::from_millis(50), io_end, sheet),
            io_end
        );
    }
}

pub fn pdf(data: &[u8], index: u32) -> crate::Result<(u32, Vec<u8>)> {
    fn convert(data: &[u8], index: u32) -> Result<(u32, Vec<u8>)> {
        use windows::{
            Data::Pdf::{PdfDocument, PdfPageRenderOptions},
            Storage::Streams::IRandomAccessStream,
            Win32::System::WinRT::{
                CreateRandomAccessStreamOverStream, RoInitialize, RoUninitialize, BSOS_DEFAULT,
                RO_INIT_MULTITHREADED,
            },
        };
        if data.len() > 16 * MIB || !data.starts_with(b"%PDF-") {
            return Err("pdf header".into());
        }
        struct Ro;
        impl Drop for Ro {
            fn drop(&mut self) {
                unsafe { RoUninitialize() }
            }
        }
        // SAFETY: both streams are memory backed. WinRT is balanced even on
        // error; no local paths or hyperlinks are executed.
        unsafe {
            RoInitialize(RO_INIT_MULTITHREADED)?;
            let _ro = Ro;
            let source = memory_stream(data)?;
            let input: IRandomAccessStream =
                CreateRandomAccessStreamOverStream(&source, BSOS_DEFAULT)?;
            let doc = PdfDocument::LoadFromStreamAsync(&input)?.join()?;
            let count = doc.PageCount()?;
            if index >= count || count > 100_000 {
                return Err("page index".into());
            }
            let page = doc.GetPage(index)?;
            let size = page.Size()?;
            if !(1.0..=50000.).contains(&size.Width) || !(1.0..=50000.).contains(&size.Height) {
                return Err("pdf dimensions".into());
            }
            let ratio = (1440. / size.Width.max(size.Height)).min(2.0);
            let options = PdfPageRenderOptions::new()?;
            options.SetDestinationWidth(((size.Width * ratio) as u32).max(1))?;
            options.SetDestinationHeight(((size.Height * ratio) as u32).max(1))?;
            let target = CreateStreamOnHGlobal(HGLOBAL::default(), true)?;
            let dst: IRandomAccessStream =
                CreateRandomAccessStreamOverStream(&target, BSOS_DEFAULT)?;
            page.RenderWithOptionsToStreamAsync(&dst, &options)?
                .join()?;
            page.Close()?;
            let mut len = 0;
            target.Seek(0, STREAM_SEEK_END, Some(&mut len))?;
            if len == 0 || len > 12 * MIB as u64 {
                return Err("invalid pdf frame".into());
            }
            let mut raw = vec![0u8; len as usize];
            let mut read = 0;
            target.Seek(0, STREAM_SEEK_SET, None)?;
            target
                .Read(raw.as_mut_ptr().cast(), len as u32, Some(&mut read))
                .ok()?;
            if read as u64 != len {
                return Err("incomplete PDF page".into());
            }
            Ok((count, encode(&raw, 1440, 768 * 1024)?.bytes))
        }
    }
    convert(data, index).map_err(|_| "PDF 受保护、已损坏或该页不存在")
}
