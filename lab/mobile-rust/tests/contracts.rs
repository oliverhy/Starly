use serde_json::{json, to_value};
use starly_mobile_lab::{
    markdown::Renderer,
    merge::merge,
    parse::parse,
    stream::{Frame, Reducer},
};

#[test]
fn utf16_and_receipts() {
    let value = json!({"messages":[
        {"id":"local-1","role":"user","deliveryState":"unconfirmed"},
        {"role":"assistant","text":"🌏","resources":[{"kind":"web","url":"offline",
        "inlineRanges":[{"kind":"link","start":0,"length":2},{"kind":"link","start":0,"length":3}]}]}
    ]});
    let t = parse(value.to_string().as_bytes()).unwrap();
    assert_eq!(t.messages.len(), 1);
    assert_eq!(
        json!(t.messages[0])["resources"][0]["inlineRanges"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
}

#[test]
fn settled_reply_wins_over_late_draft() {
    let old=parse(br#"{"messages":[{"id":"m","turnId":"t","role":"assistant","text":"OK","turnState":"completed"}]}"#).unwrap();
    let page=parse(br#"{"messages":[{"id":"m","turnId":"t","role":"assistant","text":"OK earlier long draft","turnState":"active"}]}"#).unwrap();
    let output = merge(&old.messages, &page.messages);
    assert_eq!(output.len(), 1);
    assert_eq!(output[0].text, "OK");
}

#[test]
fn replay_preserves_each_value_and_invalidates_bad_base() {
    let mut cache = Reducer::default();
    let events = json!([
        {"id":"t","messages":[{"id":"m","role":"assistant","text":"🌍"}]},
        {"id":"t","updateMode":"delta","messages":[
            {"id":"m","role":"assistant","textAppend":"A","textBaseTail":"🌍","textBaseLength":2},
            {"id":"m","role":"assistant","textAppend":"B","textBaseTail":"A","textBaseLength":3}
        ]},
        {"id":"t","updateMode":"delta","messages":[
            {"id":"m","role":"assistant","textAppend":"C","textBaseTail":"B","textBaseLength":3}
        ]},
        {"id":"t","updateMode":"delta","messages":[
            {"id":"m","role":"assistant","textAppend":"C","textBaseTail":"B","textBaseLength":4}
        ]}
    ]);
    let frames: Vec<Frame> = serde_json::from_value(events).unwrap();
    let trace: Vec<_> = frames
        .iter()
        .map(|f| to_value(cache.step(f)).unwrap())
        .collect();
    assert_eq!(trace[1]["texts"], json!(["🌍A", "🌍AB"]));
    assert_eq!(trace[2]["valid"], false);
    assert_eq!(trace[3]["valid"], false);
}

#[test]
fn fast_open_fence_matches_rescan_for_every_prefix() {
    let mut md = Renderer::default();
    let mut reference = Renderer::default();
    reference.disable_code_cache = true;
    for source in [
        "标题 🌏\n\n```rust\nlet emoji = '🌏';\n``\n```\n\n结尾",
        "替换内容\r\n\r\n~~~~ts\r\n~~~\r\n~~~~\r\n- [x] OK",
        "```\n  ```x\n```\n\n正文\n\n```\n修订内容",
        "正文 :codex-annotation{index=\"1\"}\n\n```\n\n```",
    ] {
        for (i, _) in source
            .char_indices()
            .chain(std::iter::once((source.len(), ' ')))
        {
            assert_eq!(
                to_value(md.render(&source[..i])).unwrap(),
                to_value(reference.render(&source[..i])).unwrap()
            );
        }
    }
}
