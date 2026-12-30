//! Standalone synthetic fixtures. No installed desktop, account, session or phone.
use super::*;
use std::{
    fs,
    io::{Cursor, Write},
    path::Path,
};
use tokio::sync::mpsc;
fn service(dir: &Path) -> (Service, mpsc::Receiver<(String, V)>) {
    let (tx, rx) = mpsc::channel(20);
    fs::create_dir_all(dir.join("sessions_home")).unwrap();
    fs::create_dir_all(dir.join("StarlyBridge")).unwrap();
    let svc = Service::new(
        dir.join("sessions_home"),
        dir.join("StarlyBridge/phone_attachments"),
        "temporary".to_owned(),
        tx,
    );
    svc.set_peer("a", "phone", true, false);
    svc.set_peer("b", "guest", false, true);
    (svc, rx)
}
fn bmp() -> Vec<u8> {
    let mut data = vec![0_u8; 54 + 64 * 64 * 3];
    let n = data.len() as u32;
    data[..2].copy_from_slice(b"BM");
    for (start, v) in [
        (2, n),
        (10, 54),
        (14, 40),
        (18, 64),
        (22, 64),
        (26, 0x0018_0001),
    ] {
        data[start..start + 4].copy_from_slice(&v.to_le_bytes());
    }
    for (i, b) in data[54..].iter_mut().enumerate() {
        *b = (i * 29) as u8
    }
    data
}
fn register(svc: &Service, path: &Path) -> V {
    svc.resource_mapper()(
        "thread",
        json!({"kind":"file","localPath":path,"title":"标题","line":42}),
    )
    .expect("register")
}
// Uncompressed 1-bit rows, with two palette entries. A high pixel count
// does not imply the original has to exceed the 6 MiB transfer cap.
fn monochrome(width: u32, height: u32) -> Vec<u8> {
    let size = 62 + width.div_ceil(32) * 4 * height;
    let mut data = vec![0_u8; size as usize];
    data[..2].copy_from_slice(b"BM");
    for (offset, v) in [
        (2, size),
        (10, 62),
        (14, 40),
        (18, width),
        (22, height),
        (26, 0x0001_0001),
        (58, 0x00ff_ffff),
    ] {
        data[offset..offset + 4].copy_from_slice(&v.to_le_bytes());
    }
    data
}
#[tokio::test]
async fn screen_and_camera_sizes_do_not_conflate_thumbnail_and_original_limits() {
    for (w, h) in [(3840, 2160), (4032, 3024)] {
        let small = codec::raster(&monochrome(w, h), 192, 24 * 1024).unwrap();
        assert_eq!((small.width, small.height), (192, 192 * h / w));
    }
    let d = tempfile::tempdir().unwrap();
    let (svc, mut rx) = service(d.path());
    let path = d.path().join("large.bmp");
    let payload = monochrome(8192, 5120);
    fs::write(&path, &payload).unwrap();
    let card = register(&svc, &path);
    assert_eq!(card["downloadable"], true);
    assert!(svc.handle("a", request(&card, "thumbnail")).await);
    assert_eq!(rx.recv().await.unwrap().1["type"], "error");
    let mut req = request(&card, "");
    req["acceptResourceChunks"] = true.into();
    let worker = tokio::spawn(async move { svc.handle("a", req).await });
    let mut data = Vec::new();
    let mut index = 0;
    while data.len() < payload.len() {
        let packet = tokio::time::timeout(std::time::Duration::from_secs(14), rx.recv())
            .await
            .unwrap()
            .unwrap()
            .1;
        assert_eq!(packet["type"], "codex_resource_chunk");
        assert_eq!(packet["index"], index);
        data.extend(decode(s(&packet, "data")).unwrap());
        index += 1;
    }
    assert!(worker.await.unwrap());
    assert!(data == payload);
}
fn request(card: &V, mode: &str) -> V {
    json!({"type":"codex_resource_request","id":"rq","threadId":"thread","resourceId":card["resourceId"],"version":card["version"],"previewMode":mode})
}
#[test]
fn local_files_only_and_replacement() {
    let d = tempfile::tempdir().unwrap();
    let p = d.path().join("first.txt");
    fs::write(&p, b"hello").unwrap();
    let src = disk::Source::open(&p).unwrap();
    assert!(src.verify(&p).is_ok());
    let version = src.stamp.version();
    assert!(hex(&version, 32));
    fs::write(&p, b"larger").unwrap();
    assert!(src.verify(&p).is_err());
    fs::hard_link(&p, d.path().join("second.txt")).unwrap();
    assert!(disk::Source::open(&p).is_err());
    for invalid in [
        r"\\machine\share\file",
        r"\\?\UNC\machine\dir\file",
        r"\\.\pipe\invalid",
        "relative.txt",
    ] {
        assert!(disk::Source::open(Path::new(invalid)).is_err())
    }
    for name in [
        "nul", "con.dat", "bad:ads", "COM1.txt", "name.", "..", "Lpt2", "sub/name",
    ] {
        assert!(!disk::file_name_valid(name.as_ref()))
    }
}
#[tokio::test]
async fn range_does_not_cross_versions_or_devices() {
    let d = tempfile::tempdir().unwrap();
    let (svc, mut rx) = service(d.path());
    let p = d.path().join("data.mp4");
    fs::write(&p, b"abcd123").unwrap();
    let card = register(&svc, &p);
    assert_eq!(card["previewKind"], "video");
    let mut req = request(&card, "range");
    req["offset"] = 2.into();
    req["length"] = 12.into();
    for (peer, mode) in [("a", "codex_resource"), ("b", "error")] {
        assert!(svc.handle(peer, req.clone()).await);
        let (key, ans) = rx.recv().await.unwrap();
        assert_eq!(key, peer);
        assert_eq!(ans["type"], mode, "{ans}");
        if peer == "a" {
            assert_eq!(ans["data"], b64(b"cd123"));
            assert_eq!(ans["total"], 7)
        }
    }
    for (prop, bad) in [
        ("threadId", "other".into()),
        ("version", "old".into()),
        ("offset", (-1).into()),
        ("length", 0.into()),
        ("length", 262145.into()),
    ] {
        let mut item = req.clone();
        item[prop] = bad;
        svc.handle("a", item).await;
        assert_eq!(rx.recv().await.unwrap().1["type"], "error")
    }
    fs::write(&p, b"changed!").unwrap();
    svc.handle("a", req).await;
    assert_eq!(rx.recv().await.unwrap().1["type"], "error")
}
#[tokio::test]
async fn windows_raster_and_inline_frame() {
    let d = tempfile::tempdir().unwrap();
    let (svc, mut rx) = service(d.path());
    let pic = bmp();
    let jpeg = codec::small(&pic).expect("WIC JPEG");
    assert!(jpeg.starts_with(&[255, 216]) && jpeg.len() <= 24 * 1024);
    let source = format!("data:image/bmp;base64,{}", b64(&pic));
    let map = svc.frame_mapper();
    let frame = map(
        json!({"id":"thread","messages":[{"role":"assistant","text":"plain"},{"role":"user","images":[source]}]}),
    );
    assert_eq!(
        frame["messages"][0],
        json!({"role":"assistant","text":"plain"})
    );
    let reference = frame["messages"][1]["images"][0].as_str().unwrap();
    let rid = reference
        .strip_prefix("starly-frame:")
        .unwrap()
        .split(':')
        .next()
        .unwrap();
    let mut req = request(&json!({"resourceId":rid,"version":rid}), "inlineFrame");
    svc.handle("a", req.clone()).await;
    assert_eq!(rx.recv().await.unwrap().1["mimeType"], "image/jpeg");
    req["threadId"] = "other".into();
    svc.handle("a", req).await;
    assert_eq!(rx.recv().await.unwrap().1["type"], "error");
}

#[tokio::test]
async fn local_and_embedded_images_downsample_once() {
    let d = tempfile::tempdir().unwrap();
    let (svc, _) = service(d.path());
    let picture = bmp();
    let raw = format!("data:image/bmp;base64,{}", b64(&picture));
    let map = svc.resource_mapper();
    let reduced = map("thread", json!({"kind":"embeddedPreview","source":raw})).unwrap();
    assert!(s(&reduced, "_inlineImage").starts_with("data:image/jpeg;base64,"));
    let path = d.path().join("preview.bmp");
    fs::write(&path, &picture).unwrap();
    let image = map(
        "thread",
        json!({"kind":"image","localPath":path,"showInline":true}),
    )
    .unwrap();
    assert_eq!(image["_inlineImage"], reduced["_inlineImage"]);
    let normal = map("thread", json!({"kind":"image","localPath":path})).unwrap();
    assert!(normal.get("_inlineImage").is_none());
    let repeated = map(
        "thread",
        json!({"kind":"image","localPath":path,"showInline":true}),
    )
    .unwrap();
    assert_eq!(repeated, image);
}
fn preview(path: &Path, kind: &str, index: usize) -> Result<V> {
    let mut src = disk::Source::open(path)?;
    let bytes = document::render(
        &mut src,
        path,
        kind,
        index,
        std::collections::HashMap::new(),
    )?;
    Ok(serde_json::from_slice(&bytes).unwrap())
}
#[test]
fn web_document_does_not_fetch_and_preserves_local_style() {
    let d = tempfile::tempdir().unwrap();
    let p = d.path().join("view.html");
    let pic = d.path().join("ok.png");
    fs::write(&pic, b"local").unwrap();
    fs::write(&p,r#"<head><style>.ok{color:green}</style></head><p class="ok" onclick="bad()">safe</p><script>bad()</script><img src="ok.png"><img src="%2e%2e/ok.png"><img src="https://example.invalid/bad"><img src="//bad"><a href="javascript:bad()">bad link</a><a href="https://example.invalid/page">link</a><iframe>broken</iframe><i style="background:url(https://example.invalid/bad)">test</i>"#).unwrap();
    let restricted = preview(&p, "html", 0).unwrap();
    let html = s(&restricted, "html");
    assert!(
        html.contains("color:green")
            && html.contains("class=\"ok\"")
            && html.contains("https://example.invalid/page"),
        "{html}"
    );
    for banned in [
        "onclick",
        "script",
        "bad()",
        "<img",
        "invalid/bad",
        "broken",
        "background",
    ] {
        assert!(!html.contains(banned), "{html}")
    }
    let assets =
        std::collections::HashMap::from([(pic.clone(), disk::Source::open(&pic).unwrap().stamp)]);
    let view =
        document::render(&mut disk::Source::open(&p).unwrap(), &p, "html", 0, assets).unwrap();
    assert_eq!(
        String::from_utf8(view)
            .unwrap()
            .matches("data:image/png;base64,")
            .count(),
        1
    );
    assert!(preview(&p, "html", 1).is_err());
}
#[test]
fn safe_svg_markdown_csv_and_utf16() {
    let d = tempfile::tempdir().unwrap();
    let p = d.path().join("preview.txt");
    fs::write(
        &p,
        "# 标题\n\n<script>evil()</script>\n\n[link](javascript:bad)\n\n**hello**",
    )
    .unwrap();
    let data = preview(&p, "markdown", 0).unwrap();
    let body = s(&data, "html");
    assert!(
        body.contains("<h1>标题</h1>")
            && body.contains("<strong>hello</strong>")
            && !body.contains("<script>")
            && !body.contains("javascript:"),
        "{body}"
    );
    fs::write(&p, "a,b\n1,\"2,3\"\n<script>,x").unwrap();
    let data = preview(&p, "table", 0).unwrap();
    assert!(
        s(&data, "html").contains("<td>2,3</td>") && s(&data, "html").contains("&lt;script&gt;")
    );
    fs::write(&p,r#"<svg xmlns="http://www.w3.org/2000/svg"><script>evil()</script><path d="M0 0" fill="url(http://example.invalid)" onclick="bad"/></svg>"#).unwrap();
    let svg = preview(&p, "vector", 0).unwrap();
    let encoded = s(&svg, "html")
        .split_once(";base64,")
        .unwrap()
        .1
        .split('"')
        .next()
        .unwrap();
    let clean = String::from_utf8(decode(encoded).unwrap()).unwrap();
    assert!(
        clean.contains("M0 0")
            && !clean.contains("url(")
            && !clean.contains("onclick")
            && !clean.contains("script")
    );
    fs::write(&p, "<!DOCTYPE svg><svg/>").unwrap();
    assert!(preview(&p, "vector", 0).is_err());
    fs::write(
        &p,
        "\u{feff}中文"
            .encode_utf16()
            .flat_map(u16::to_le_bytes)
            .collect::<Vec<_>>(),
    )
    .unwrap();
    assert_eq!(preview(&p, "source", 0).unwrap()["html"], "<pre>中文</pre>");
    fs::write(&p, b"\0binary").unwrap();
    assert!(preview(&p, "source", 0).is_err());
    fs::write(&p, format!("{}🌈", "x".repeat(384 * 1024 - 2))).unwrap();
    assert!(s(&preview(&p, "source", 0).unwrap(), "html").contains("384 KiB"))
}
fn zip(parts: &[(&str, &str)]) -> Vec<u8> {
    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    for (name, data) in parts {
        writer
            .start_file(
                *name,
                zip::write::SimpleFileOptions::default()
                    .compression_method(zip::CompressionMethod::Deflated),
            )
            .unwrap();
        writer.write_all(data.as_bytes()).unwrap();
    }
    writer.finish().unwrap().into_inner()
}
#[test]
fn zip_docx_pptx_xlsx_stay_in_memory() {
    let d = tempfile::tempdir().unwrap();
    let p = d.path().join("text.zip");
    let word = format!(
        r#"<w:document xmlns:w="word" xmlns:r="rel"><w:body><w:p><w:t>one</w:t><w:blip r:embed="id"/></w:p><w:tbl><w:tr><w:tc><w:t>&lt;hello&gt;</w:t></w:tc></w:tr></w:tbl>{}<w:p><w:t>last page</w:t></w:p></w:body></w:document>"#,
        "<w:p/>".repeat(28)
    );
    let parts = [
        ("word/document.xml", word.as_str()),
        (
            "word/_rels/document.xml.rels",
            r#"<Relationships><Relationship Id="id" Type="a/image" Target="media/p.jpg"/></Relationships>"#,
        ),
        ("word/media/p.jpg", "fixture"),
        (
            "ppt/presentation.xml",
            r#"<p:presentation xmlns:p="presentation" xmlns:r="rel"><p:sldId id="5" r:id="part"/></p:presentation>"#,
        ),
        (
            "ppt/_rels/presentation.xml.rels",
            r#"<Relationships><Relationship Id="part" Target="slides/slide2.xml"/></Relationships>"#,
        ),
        (
            "ppt/slides/slide2.xml",
            "<part><p><t>slide title</t></p></part>",
        ),
        (
            "xl/workbook.xml",
            r#"<workbook xmlns:r="rel"><sheet name="统计" r:id="part"/></workbook>"#,
        ),
        (
            "xl/_rels/workbook.xml.rels",
            r#"<Relationships><Relationship Id="part" Target="/xl/worksheets/sheet1.xml"/></Relationships>"#,
        ),
        (
            "xl/worksheets/sheet1.xml",
            r#"<worksheet><row r="1"><c r="A1" t="s"><v>0</v></c><c r="D1"><f>SUM(A1)</f></c><c r="AA1"><v>out of bound</v></c></row></worksheet>"#,
        ),
        ("xl/sharedStrings.xml", "<sst><si><t>shared</t></si></sst>"),
        ("../outside-test.tmp", "never extracted"),
    ];
    let mut bytes = zip(&parts);
    fs::write(&p, &bytes).unwrap();
    let first = preview(&p, "word", 0).unwrap();
    assert_eq!(first["count"], 2);
    assert!(
        s(&first, "html").contains("&lt;hello&gt;")
            && s(&first, "html").contains("data:image/jpeg;base64,")
    );
    assert!(s(&preview(&p, "word", 1).unwrap(), "html").contains("last page"));
    assert!(preview(&p, "word", 2).is_err());
    let sheet = preview(&p, "sheets", 0).unwrap();
    assert_eq!(sheet["title"], "统计");
    assert!(
        s(&sheet, "html").contains("shared")
            && s(&sheet, "html").contains("=SUM(A1)")
            && !s(&sheet, "html").contains("out of bound")
    );
    assert!(s(&preview(&p, "slides", 0).unwrap(), "html").contains("slide title"));
    assert!(s(&preview(&p, "archive", 0).unwrap(), "html").contains("outside-test"));
    assert_eq!(fs::read_dir(d.path()).unwrap().count(), 1);
    let end = bytes.len() - 22;
    bytes[end + 10..end + 12].copy_from_slice(&u16::MAX.to_le_bytes());
    fs::write(&p, &bytes).unwrap();
    assert!(preview(&p, "archive", 0).is_err());
    fs::write(
        &p,
        zip(&[(
            "word/document.xml",
            "<!DOCTYPE a><document><body/></document>",
        )]),
    )
    .unwrap();
    assert!(preview(&p, "word", 0).is_err())
}

#[tokio::test]
async fn protect_private_roots_even_with_windows_aliases() {
    let d = tempfile::tempdir().unwrap();
    let (svc, mut rx) = service(d.path());
    let map = svc.resource_mapper();
    for rel in [
        "sessions_home/config.toml",
        "sessions_home/auth.json",
        "StarlyBridge/config.json",
        "StarlyBridge/queue.db",
        "StarlyBridge/phone_attachments/stage.json",
        "StarlyBridge/phone_attachments/aa-bb/file-x.txt",
    ] {
        let path = d.path().join(rel);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(&path, "artificial fixture").unwrap();
        let canonical = fs::canonicalize(&path).unwrap();
        for alias in [
            &path,
            &canonical,
            &std::path::PathBuf::from(canonical.to_string_lossy().to_ascii_uppercase()),
            &std::path::PathBuf::from(path.to_string_lossy().to_ascii_lowercase()),
        ] {
            assert!(
                map("thread", json!({"localPath":alias})).is_none(),
                "accepted {alias:?}"
            );
            assert!(map("thread", json!({"kind":"visualization","localPath":alias})).is_none());
        }
    }
    let home = d.path().join("sessions_home");
    let vis = home.join("visualizations/2026/thread/index.html");
    fs::create_dir_all(vis.parent().unwrap()).unwrap();
    fs::write(&vis, b"<h1>One</h1>").unwrap();
    assert!(map("other", json!({"kind":"visualization","localPath":vis})).is_none());
    assert!(map("thread", json!({"localPath":vis})).is_none());
    let card = map("thread", json!({"kind":"visualization","localPath":vis})).unwrap();
    svc.handle("a", request(&card, "")).await;
    assert_eq!(rx.recv().await.unwrap().1["data"], b64(b"<h1>One</h1>"));
    fs::write(&vis, b"<h1>Two</h1>").unwrap();
    svc.handle("a", request(&card, "")).await;
    assert_eq!(rx.recv().await.unwrap().1["type"], "error");
    let generated = home.join("generated_images/thread/a.png");
    fs::create_dir_all(generated.parent().unwrap()).unwrap();
    fs::write(&generated, b"PNG").unwrap();
    assert!(map("thread", json!({"kind":"image","localPath":generated})).is_some());
}
#[tokio::test]
async fn task_output_images_resolve_by_immutable_line() {
    let d = tempfile::tempdir().unwrap();
    let (svc, mut rx) = service(d.path());
    let path = d
        .path()
        .join("sessions_home/sessions/rollout-fixture-thread.jsonl");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    let data = b"fixture";
    let line=json!({"payload":{"output":[{"type":"commentary"},{"type":"input_image","image_url":format!("data:image/png;base64,{}",b64(data))}]}}).to_string();
    fs::write(&path, format!("{{}}\n{line}\r\n")).unwrap();
    let raw = json!({"rolloutPath":path,"rolloutOffset":3,"rolloutHash":digest(line.as_bytes()),"imageIndex":1,"size":data.len(),"mimeType":"image/png","name":"output.png"});
    assert!(svc.resource_mapper()("other", raw.clone()).is_none());
    let card = svc.resource_mapper()("thread", raw).unwrap();
    fs::File::options()
        .append(true)
        .open(&path)
        .unwrap()
        .write_all(b"{}\n")
        .unwrap();
    svc.handle("a", request(&card, "")).await;
    assert_eq!(rx.recv().await.unwrap().1["data"], b64(data));
    fs::write(&path, format!("{{}}\n{line} \r\n")).unwrap();
    svc.handle("a", request(&card, "")).await;
    assert_eq!(rx.recv().await.unwrap().1["type"], "error");
}
fn staged(id: &str, data: &[u8]) -> V {
    json!({"type":"codex_image_stage","id":"request","transferId":id,"originalRequestId":id,"imageMimeType":"image/png","sha256":digest(data),"data":b64(data),"imageBytes":data.len(),"chunkIndex":0,"chunkCount":1})
}
#[tokio::test]
async fn image_batch_owner_order_retries_and_creation() {
    let d = tempfile::tempdir().unwrap();
    let (svc, mut rx) = service(d.path());
    for (key, data) in [("id-1", b"abc"), ("id-2", b"def"), ("id-1", b"abc")] {
        svc.handle("a", staged(key, data)).await;
        assert_eq!(rx.recv().await.unwrap().1["type"], "codex_image_ready")
    }
    svc.handle("a", staged("id-1", b"zzz")).await;
    assert_eq!(rx.recv().await.unwrap().1["type"], "error");
    let packet = json!({"type":"codex_image_send","id":"r","deliveryMode":"native_queue","threadId":"thread","text":"ok","imageStageIds":["id-2","id-1"],"imageBatchCount":2});
    let answer = svc.resolve_send("a", packet.clone()).await.unwrap();
    assert_eq!(
        answer,
        json!({"type":"codex_image_send","id":"r","threadId":"thread","deliveryMode":"native_queue","text":"ok","images":["data:image/png;base64,ZGVm","data:image/png;base64,YWJj"]})
    );
    svc.set_peer("c", "another", true, false);
    assert!(svc.resolve_send("c", packet.clone()).await.is_err());
    let mut duplicate = packet.clone();
    duplicate["imageStageIds"] = json!(["id-2", "id-2"]);
    assert!(svc.resolve_send("a", duplicate).await.is_err());
    let mut inline = packet.clone();
    inline["imageData"] = "file:///invalid".into();
    assert!(svc.resolve_send("a", inline).await.is_err());
    let mut create = packet.clone();
    create["type"] = "codex_create".into();
    assert!(svc.resolve_send("a", create.clone()).await.is_ok());
    assert!(svc.resolve_send("a", create).await.is_err());
    svc.handle("a", staged("id-2", b"new")).await;
    assert_eq!(rx.recv().await.unwrap().1["type"], "codex_image_ready");
    svc.disconnect("a");
    svc.set_peer("a", "phone", true, false);
    let mut one = packet;
    one["imageBatchCount"] = 1.into();
    one["imageStageIds"] = json!(["id-2"]);
    assert!(svc.resolve_send("a", one).await.is_err());
}
#[test]
fn ordered_chunks_require_full_hash_and_matching_request() {
    let bytes = vec![94u8; 225000];
    let encoded = b64(&bytes);
    let mut cache = images::Images::default();
    let mut first = staged("k", &bytes);
    first["type"] = "codex_image_chunk".into();
    first["chunkCount"] = 2.into();
    first["data"] = encoded[..256 * 1024].into();
    let mut second = first.clone();
    second["chunkIndex"] = 1.into();
    second["data"] = encoded[256 * 1024..].into();
    let send = json!({"type":"codex_image_send","id":"k","imageTransferId":"k"});
    assert!(cache.add("a", &second, false).is_err());
    assert!(!cache.add("a", &first, false).unwrap());
    assert!(!cache.add("a", &first, false).unwrap());
    assert!(cache.chunked("a", &send).is_err());
    assert!(cache.add("a", &second, false).unwrap());
    assert!(cache.add("a", &second, false).unwrap());
    assert_eq!(
        cache.chunked("a", &send).unwrap(),
        [format!("data:image/png;base64,{encoded}")]
    );
    let mut tampered = second;
    tampered["data"] = "A".repeat(encoded.len() - 256 * 1024).into();
    assert!(cache.add("b", &first, false).is_ok());
    assert!(cache.add("b", &tampered, false).is_err());
    assert!(cache.chunked("b", &send).is_err());
}

#[tokio::test]
async fn resumed_file_stage_is_bound_to_device_and_private_metadata() {
    let d = tempfile::tempdir().unwrap();
    let (svc, mut rx) = service(d.path());
    let id = "file-v1-abcd1234abcd1234";
    let mut file = json!({"type":"codex_file_stage","id":"request","action":"begin","transferId":id,"name":"示例.txt","size":6});
    for (action, at, data, offset) in [
        ("begin", 0, "", 0),
        ("append", 0, "abc", 3),
        ("append", 0, "abc", 3),
        ("begin", 0, "", 3),
        ("append", 3, "def", 6),
        ("finish", 0, "", 6),
        ("finish", 0, "", 6),
    ] {
        file["action"] = action.into();
        file["data"] = b64(data.as_bytes()).into();
        file["offset"] = at.into();
        file["sha256"] = digest(b"abcdef").into();
        if at == 3 {
            svc.disconnect("a");
            svc.set_peer("a", "phone", true, true);
        }
        svc.handle("a", file.clone()).await;
        let answer = rx.recv().await.unwrap().1;
        assert_eq!(answer["ok"], true, "{action} {answer}");
        assert_eq!(answer["offset"], offset);
    }
    let packet = json!({"type":"codex_image_send","id":"r","text":"正文","imageBatchCount":1,"imageStageIds":[id]});
    svc.set_peer("c", "another", true, false);
    assert!(svc.resolve_send("c", packet.clone()).await.is_err());
    let data = svc.resolve_send("a", packet.clone()).await.unwrap();
    assert_eq!(data["images"], json!([]));
    let path = Path::new(s(&data, "text").lines().last().unwrap());
    assert!(path.starts_with(d.path()) && path.ends_with("file-示例.txt"));
    assert_eq!(fs::read(path).unwrap(), b"abcdef");
    let map = svc.resource_mapper();
    assert!(map("thread", json!({"localPath":path})).is_some());
    assert!(map(
        "thread",
        json!({"localPath":path.with_file_name("stage.json")})
    )
    .is_none());
    fs::write(path, b"replacement").unwrap();
    assert!(map("thread", json!({"localPath":path})).is_none());
    assert!(svc.resolve_send("a", packet).await.is_err());
    file["size"] = (201 * MIB).into();
    file["action"] = "begin".into();
    svc.handle("a", file).await;
    assert_eq!(rx.recv().await.unwrap().1["ok"], false)
}

fn synthetic_pdf() -> Vec<u8> {
    let mut pdf = String::from("%PDF-1.4\n");
    let content = "0 0 1 rg 20 20 160 40 re f\n";
    let objects = [
        "<< /Type /Catalog /Pages 2 0 R >>".to_owned(),
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>".to_owned(),
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Contents 4 0 R /Resources <<>> >>"
            .to_owned(),
        format!(
            "<< /Length {} >>\nstream\n{content}endstream",
            content.len()
        ),
    ];
    let mut entries = String::from("0000000000 65535 f \n");
    for (i, object) in objects.iter().enumerate() {
        entries.push_str(&format!("{:010} 00000 n \n", pdf.len()));
        pdf.push_str(&format!("{} 0 obj\n{}\nendobj\n", i + 1, object));
    }
    let offset = pdf.len();
    pdf.push_str(&format!(
        "xref\n0 5\n{entries}trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n{offset}\n%%EOF\n"
    ));
    pdf.into_bytes()
}
#[test]
fn windows_pdf_page_and_bad_index() {
    let data = synthetic_pdf();
    let (count, image) = codec::pdf(&data, 0).expect("Data.Pdf single page");
    assert_eq!(count, 1);
    assert!(image.starts_with(&[255, 216]));
    assert!(codec::pdf(&data, 1).is_err());
    assert!(codec::pdf(b"not a pdf", 0).is_err());
}
// Generate a local 2-second AVI/MJPEG without bundling or invoking an encoder.
fn synthetic_video() -> Vec<u8> {
    fn ints(nums: &[u32]) -> Vec<u8> {
        nums.iter().copied().flat_map(u32::to_le_bytes).collect()
    }
    fn chunk(tag: &[u8; 4], data: &[u8]) -> Vec<u8> {
        let mut out = tag.to_vec();
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(data);
        if data.len() % 2 == 1 {
            out.push(0)
        }
        out
    }
    fn list(tag: &[u8; 4], data: &[u8]) -> Vec<u8> {
        chunk(b"LIST", &[tag.as_slice(), data].concat())
    }
    let frame = codec::small(&bmp()).unwrap();
    let n = frame.len() as u32;
    let avih = chunk(
        b"avih",
        &ints(&[100000, n * 10, 0, 16, 20, 0, 1, n, 64, 64, 0, 0, 0, 0]),
    );
    let strh = chunk(
        b"strh",
        &[
            b"vidsMJPG".as_slice(),
            &ints(&[0, 0, 0, 1, 10, 0, 20, n, u32::MAX, 0, 0, 64 | 64 << 16]),
        ]
        .concat(),
    );
    let strf = chunk(
        b"strf",
        &ints(&[
            40,
            64,
            64,
            24 << 16 | 1,
            u32::from_le_bytes(*b"MJPG"),
            64 * 64 * 3,
            0,
            0,
            0,
            0,
        ]),
    );
    let hdrl = list(
        b"hdrl",
        &[avih, list(b"strl", &[strh, strf].concat())].concat(),
    );
    let mut frames = Vec::new();
    let mut index = Vec::new();
    for _ in 0..20 {
        index.extend_from_slice(b"00dc");
        index.extend(ints(&[0x10, frames.len() as u32 + 4, n]));
        frames.extend(chunk(b"00dc", &frame));
    }
    chunk(
        b"RIFF",
        &[
            b"AVI ".as_slice(),
            &hdrl,
            &list(b"movi", &frames),
            &chunk(b"idx1", &index),
        ]
        .concat(),
    )
}
#[test]
fn windows_video_poster_and_sheet() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path().join("clip.avi");
    fs::write(&path, synthetic_video()).unwrap();
    let poster = codec::poster(&path, false).expect("MF video poster");
    assert!(poster.starts_with(&[255, 216]));
    let sheet = codec::poster(&path, true).expect("MF contact sheet");
    assert!(sheet.starts_with(&[255, 216]));
    fs::write(&path, b"https://example.invalid/test").unwrap();
    assert!(codec::poster(&path, false).is_err());
}

/// Generate the same inert H.264 input as qa/test_wire.py. Only the test
/// generator needs a local ffmpeg; the actual decoder is Windows MF.
#[test]
#[ignore = "set STARLY_TEST_FFMPEG to a local ffmpeg executable"]
fn windows_h264_cold_then_concurrent_posters() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path().join("视频.mp4");
    let tool = std::env::var_os("STARLY_TEST_FFMPEG").expect("absolute path to ffmpeg");
    assert!(std::path::Path::new(&tool).is_absolute());
    let generated = std::process::Command::new(tool)
        .args([
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-threads",
            "1",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x90:d=1.2:r=12",
            "-an",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "faststart",
        ])
        .arg(&path)
        .current_dir(d.path())
        .status()
        .unwrap();
    assert!(generated.success());
    let verify = |sheet| {
        let start = std::time::Instant::now();
        let image = if sheet {
            codec::poster(&path, true).expect("H.264 contact sheet")
        } else {
            let (image, placeholder) = codec::phone_poster(&path).expect("H.264 poster");
            assert!(!placeholder, "H.264 must be decoded for this test");
            image
        };
        eprintln!("MF sheet={sheet}: {}ms", start.elapsed().as_millis());
        assert!(image.starts_with(&[255, 216]));
        assert!(image.ends_with(&[255, 217]));
        assert!(start.elapsed() < std::time::Duration::from_secs(12));
    };
    verify(false);
    std::thread::scope(|scope| {
        scope.spawn(|| verify(false));
        scope.spawn(|| verify(true));
    });
}
#[tokio::test]
async fn pending_resources_cancel_after_revoke_and_no_chunks_after_cancel() {
    let d = tempfile::tempdir().unwrap();
    let (svc, mut rx) = service(d.path());
    let path = d.path().join("picture.jpg");
    fs::write(&path, vec![42_u8; 768 * 1024]).unwrap();
    let mut req = request(&register(&svc, &path), "");
    req["acceptResourceChunks"] = true.into();
    svc.handle("a", req.clone()).await;
    for i in 0..4 {
        let answer = rx.recv().await.unwrap().1;
        assert_eq!(answer["type"], "codex_resource_chunk");
        assert_eq!(answer["index"], i);
        assert_eq!(answer["count"], 4);
    }
    let one = svc.clone();
    let work = tokio::spawn(async move { one.handle("a", req).await });
    tokio::task::yield_now().await;
    svc.handle(
        "a",
        json!({"type":"codex_resource_read_cancel","originalRequestId":"rq"}),
    )
    .await;
    work.await.unwrap();
    assert!(rx.try_recv().is_err())
}
