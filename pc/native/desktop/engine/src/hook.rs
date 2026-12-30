//! User-controlled hook registration. Never edits trust or Codex config.
//! All paths are provided by the local host; no remote packet reaches this module.
use super::*;
use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use std::{
    fmt,
    fs::OpenOptions,
    io::{Read, Write},
};
const MATCHER: &str = "^request_user_input_async$";
const HELPER: &str = "StarlyQuestion.exe";
const BAD: &str = "hooks.json 结构异常、存在重复键或无法安全读取；原文件已保留";
const INVALID: &str = "请将 StarlyQuestion.exe 放在 Bridge 同目录，路径不能含命令特殊字符。";
const WRITE: &str = "hooks.json 写入失败或已被其他程序修改，未覆盖。";

// A plain Value parser silently overwrites duplicate keys. That could change
// the *other* tools configured in the same file on the next save.
struct Unique;
impl<'de> Deserialize<'de> for Unique {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        d.deserialize_any(Unique)
    }
}
impl<'de> Visitor<'de> for Unique {
    type Value = Unique;
    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("JSON with unique keys")
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self, A::Error> {
        let mut names = HashSet::new();
        while let Some(k) = map.next_key::<String>()? {
            if !names.insert(k) {
                return Err(de::Error::custom("duplicate key"));
            }
            map.next_value::<Unique>()?;
        }
        Ok(self)
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut a: A) -> Result<Self, A::Error> {
        while a.next_element::<Unique>()?.is_some() {}
        Ok(self)
    }
    fn visit_str<E>(self, _: &str) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_bool<E>(self, _: bool) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_unit<E>(self) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_i64<E>(self, _: i64) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_u64<E>(self, _: u64) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_f64<E>(self, _: f64) -> Result<Self, E> {
        Ok(self)
    }
}
struct Existing {
    path: PathBuf,
    raw: Vec<u8>,
    stamp: Option<safe::Stamp>,
    json: V,
}
impl Existing {
    fn read(home: &Path) -> R<Self> {
        if !home.is_absolute() {
            return Err(BAD);
        }
        let path = home.join("hooks.json");
        let mut raw = Vec::new();
        let (stamp, mut json) =
            if let Some((mut file, stamp)) = safe::open(&path).map_err(|_| BAD)? {
                if stamp.1 > 4 * 1024 * 1024 {
                    return Err(BAD);
                }
                file.read_to_end(&mut raw).map_err(|_| BAD)?;
                if raw.len() as u64 != stamp.1 {
                    return Err(BAD);
                }
                let bytes = raw.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&raw);
                serde_json::from_slice::<Unique>(bytes).map_err(|_| BAD)?;
                (Some(stamp), serde_json::from_slice(bytes).map_err(|_| BAD)?)
            } else {
                (None, json!({}))
            };
        if !json.is_object() {
            return Err(BAD);
        }
        if json.get("hooks").is_none() {
            json["hooks"] = json!({})
        }
        if !json["hooks"].is_object() {
            return Err(BAD);
        }
        if json["hooks"].get("PreToolUse").is_none() {
            json["hooks"]["PreToolUse"] = json!([])
        }
        if !json["hooks"]["PreToolUse"].is_array() {
            return Err(BAD);
        }
        Ok(Self {
            path,
            stamp,
            raw,
            json,
        })
    }
    fn groups(&self) -> &Vec<V> {
        self.json["hooks"]["PreToolUse"].as_array().unwrap()
    }
    fn save(mut self, groups: Vec<V>) -> R<bool> {
        if self.groups() == &groups {
            return Ok(false);
        }
        self.json["hooks"]["PreToolUse"] = V::Array(groups);
        safe::unchanged(&self.path, self.stamp).map_err(|_| WRITE)?;
        if self.stamp.is_some() {
            let path =
                self.path
                    .with_file_name(format!("hooks.json.starly-{}-{}.bak", ms(), nonce()));
            let mut file = OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&path)
                .map_err(|_| WRITE)?;
            file.write_all(&self.raw)
                .and_then(|_| file.sync_all())
                .map_err(|_| WRITE)?;
        }
        safe::save(&self.path, self.stamp, &self.json).map_err(|_| WRITE)?;
        Ok(true)
    }
}
fn command(helper: &Path) -> R<String> {
    let s = helper.to_str().ok_or(INVALID)?;
    if !helper.is_absolute()
        || !matches!(helper.components().next(),Some(std::path::Component::Prefix(p)) if matches!(p.kind(),std::path::Prefix::Disk(_)))
        || helper.file_name().and_then(|f| f.to_str()) != Some(HELPER)
        || s.contains([
            '%', '!', '$', '\x60', '&', '|', '<', '>', '^', '"', '\r', '\n', '\0',
        ])
        || s[2..].contains(':')
    {
        return Err(INVALID);
    }
    Ok(if s.contains([' ', '\t']) {
        format!("\"{s}\"")
    } else {
        s.to_owned()
    })
}
fn owned(group: &V) -> bool {
    let Some([entry]) = group["hooks"].as_array().map(Vec::as_slice) else {
        return false;
    };
    if group["matcher"] != MATCHER
        || entry["type"] != "command"
        || group.as_object().is_none_or(|x| x.len() != 2)
        || entry.as_object().is_none_or(|x| {
            !x.keys()
                .all(|k| matches!(k.as_str(), "type" | "command" | "timeout"))
        })
    {
        return false;
    }
    let s = field(entry, "command");
    let unquoted = s
        .strip_prefix('"')
        .and_then(|x| x.strip_suffix('"'))
        .unwrap_or(s);
    command(Path::new(unquoted))
        .is_ok_and(|expected| s == expected || s == format!("\"{unquoted}\""))
}
fn available(helper: &Path) -> bool {
    command(helper).is_ok() && safe::open(helper).is_ok_and(|f| f.is_some())
}

pub fn inspect_question_hook(codex_home: &Path, helper: &Path) -> Result<V, String> {
    let old = Existing::read(codex_home)?;
    let group = old.groups().iter().find(|g| owned(g));
    let current =
        group.is_some_and(|g| command(helper).is_ok_and(|cmd| g["hooks"][0]["command"] == cmd));
    Ok(
        json!({"configured":group.is_some(),"current":current,"helperAvailable":available(helper),"manualTrustRequired":true}),
    )
}
pub fn configure_question_hook(
    codex_home: &Path,
    helper: &Path,
    enable: bool,
) -> Result<bool, String> {
    let old = Existing::read(codex_home)?;
    let mut groups = old
        .groups()
        .iter()
        .filter(|g| !owned(g))
        .cloned()
        .collect::<Vec<_>>();
    if enable {
        if !available(helper) {
            return Err(INVALID.into());
        }
        let cmd = command(helper)?;
        groups.push(
            json!({"matcher":MATCHER,"hooks":[{"type":"command","command":cmd,"timeout":140}]}),
        )
    }
    old.save(groups).map_err(str::to_owned)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    #[test]
    fn preserves_foreign_hooks_and_keeps_backup() {
        let home = std::env::temp_dir().join(format!("starly-hook {}", nonce()));
        fs::create_dir(&home).unwrap();
        let file = home.join("hooks.json");
        let exe = home.join(HELPER);
        fs::write(&exe, b"MZ synthetic; never executed").unwrap();
        let foreign = json!({"hooks":{"PreToolUse":[{"matcher":MATCHER,"hooks":[{"type":"command","command":"foreign.exe"}]}]},"custom":true});
        fs::write(&file, foreign.to_string()).unwrap();
        assert_eq!(
            inspect_question_hook(&home, &exe).unwrap()["configured"],
            false
        );
        assert!(configure_question_hook(&home, &exe, true).unwrap());
        assert_eq!(inspect_question_hook(&home, &exe).unwrap()["current"], true);
        assert!(!configure_question_hook(&home, &exe, true).unwrap());
        fs::remove_file(&exe).unwrap();
        assert!(configure_question_hook(&home, &exe, false).unwrap());
        assert_eq!(Existing::read(&home).unwrap().json, foreign);
        assert!(configure_question_hook(&home, &exe, true).is_err());
        let bad = br#"{"hooks":{"PreToolUse":[],"PreToolUse":[]}}"#;
        fs::write(&file, bad).unwrap();
        assert!(configure_question_hook(&home, &exe, false).is_err());
        assert_eq!(fs::read(&file).unwrap(), bad);
        fs::remove_file(file).unwrap();
        let backups = fs::read_dir(&home)
            .unwrap()
            .map(|f| f.unwrap().path())
            .collect::<Vec<_>>();
        assert_eq!(backups.len(), 2);
        for b in backups {
            assert_eq!(b.extension().unwrap(), "bak");
            fs::remove_file(b).unwrap()
        }
        fs::remove_dir(home).unwrap();
    }
}
