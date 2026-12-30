//! Exact public _message_signature projection. Python's default separators
//! contain spaces, and object keys are sorted even inside resource arrays.
//! Serialize borrowed rows straight into SHA-256 rather than copying images.
use crate::{list, n, s, V};
use serde::{
    ser::{SerializeMap, SerializeSeq},
    Serialize, Serializer,
};
use serde_json::ser::Formatter;
use sha2::{Digest, Sha256};
use std::io::{Result, Write};
struct Spaced;
impl Formatter for Spaced {
    fn begin_array_value<W: Write + ?Sized>(&mut self, w: &mut W, first: bool) -> Result<()> {
        if first {
            Ok(())
        } else {
            w.write_all(b", ")
        }
    }
    fn begin_object_key<W: Write + ?Sized>(&mut self, w: &mut W, first: bool) -> Result<()> {
        if first {
            Ok(())
        } else {
            w.write_all(b", ")
        }
    }
    fn begin_object_value<W: Write + ?Sized>(&mut self, w: &mut W) -> Result<()> {
        w.write_all(b": ")
    }
}
struct Ordered<'a>(&'a V);
impl Serialize for Ordered<'_> {
    fn serialize<S: Serializer>(&self, out: S) -> std::result::Result<S::Ok, S::Error> {
        match self.0 {
            V::Array(rows) => out.collect_seq(rows.iter().map(Ordered)),
            V::Object(map) => {
                let mut pairs: Vec<_> = map.iter().collect();
                pairs.sort_unstable_by_key(|(k, _)| *k);
                let mut result = out.serialize_map(Some(pairs.len()))?;
                for (key, row) in pairs {
                    result.serialize_entry(key, &Ordered(row))?
                }
                result.end()
            }
            value => value.serialize(out),
        }
    }
}
struct Rows<'a>(&'a [V]);
impl Serialize for Rows<'_> {
    fn serialize<S: Serializer>(&self, out: S) -> std::result::Result<S::Ok, S::Error> {
        let mut seq = out.serialize_seq(Some(self.0.len()))?;
        for v in self.0 {
            seq.serialize_element(&Ordered(v))?
        }
        seq.end()
    }
}
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Signature<'a> {
    activity_detail: &'a str,
    activity_detail_version: i64,
    activity_kind: &'a str,
    activity_status: &'a str,
    aliases: Rows<'a>,
    id: &'a str,
    image_count: i64,
    images: Rows<'a>,
    phase: &'a str,
    resources: Rows<'a>,
    role: &'a str,
    text: &'a str,
    turn_id: &'a str,
    turn_state: &'a str,
}
pub fn render(row: &V) -> String {
    let role = s(row, "role");
    let turn_state = match (role, s(row, "turnState")) {
        ("user", "active" | "inProgress" | "completed") => "",
        (_, value) => value,
    };
    let wire = Signature {
        activity_detail: s(row, "activityDetail"),
        activity_detail_version: n(row, "activityDetailVersion"),
        activity_kind: s(row, "activityKind"),
        activity_status: s(row, "activityStatus"),
        aliases: Rows(list(row, "aliases")),
        id: s(row, "id"),
        image_count: n(row, "imageCount"),
        images: Rows(list(row, "images")),
        phase: s(row, "phase"),
        resources: Rows(list(row, "resources")),
        role,
        text: s(row, "text"),
        turn_id: s(row, "turnId"),
        turn_state,
    };
    let mut digest = Sha256::new();
    wire.serialize(&mut serde_json::Serializer::with_formatter(
        &mut digest,
        Spaced,
    ))
    .expect("SHA writer cannot fail");
    format!("{:x}", digest.finalize())[..16].into()
}
#[test]
fn matches_wire_key_and_stays_stable_for_user_status_and_clock() {
    use crate::json;
    let mut row = json!({"id":"M","text":"中文 😀","timestamp":1,"turnState":"active","role":"user","resources":[{"version":"v","kind":"file"}]});
    let expected = r#"{"activityDetail": "", "activityDetailVersion": 0, "activityKind": "", "activityStatus": "", "aliases": [], "id": "M", "imageCount": 0, "images": [], "phase": "", "resources": [{"kind": "file", "version": "v"}], "role": "user", "text": "中文 😀", "turnId": "", "turnState": ""}"#;
    let baseline = render(&row);
    assert_eq!(
        baseline,
        &format!("{:x}", Sha256::digest(expected.as_bytes()))[..16]
    );
    for state in ["", "active", "inProgress", "completed"] {
        row["timestamp"] = 20.into();
        row["turnState"] = state.into();
        assert_eq!(render(&row), baseline)
    }
    row["turnState"] = "failed".into();
    assert_ne!(render(&row), baseline);
    row["turnState"] = "active".into();
    row["text"] = "changed".into();
    assert_ne!(render(&row), baseline);
    row["text"] = "中文 😀".into();
    row["resources"][0]["version"] = "w".into();
    assert_ne!(render(&row), baseline);
}
