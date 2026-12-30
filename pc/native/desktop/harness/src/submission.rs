//! Stable client nonce -> deterministic upstream request ID. Store no prompt
//! text. A missing response is never retried; only read-only recovery is allowed.
use crate::{json, lock, view, wire::Wire, Error, Mutex, Result, AUTH, V};
use sha2::{Digest, Sha256};
use std::{
    collections::VecDeque,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use uuid::Uuid;
pub fn upstream(sid: &str, id: &str) -> String {
    Uuid::new_v5(
        &Uuid::NAMESPACE_URL,
        format!("starly:deepseek:{sid}:{id}").as_bytes(),
    )
    .to_string()
}
fn packet(id: &str, status: &str, code: &str) -> V {
    json!({"type":"dsh_receipt","requestId":id,"status":status,"code":code})
}
type Key = (String, String);
struct Item {
    key: Key,
    hash: Option<[u8; 32]>,
    created: Instant,
    status: &'static str,
    code: String,
}
impl Item {
    fn reply(&self) -> V {
        packet(&self.key.1, self.status, &self.code)
    }
}
#[derive(Default)]
pub struct Ledger(Mutex<VecDeque<Item>>);
struct Ticket<'a> {
    ledger: &'a Ledger,
    key: Key,
}
impl Drop for Ticket<'_> {
    fn drop(&mut self) {
        if let Some(item) = lock(&self.ledger.0)
            .iter_mut()
            .find(|r| r.key == self.key && r.status == "sending")
        {
            item.status = "uncertain";
            item.code = "no-receipt".into();
        }
    }
}
fn room(rows: &mut VecDeque<Item>) -> Result<()> {
    if rows.len() >= 1024 {
        // Preserve all in-flight and currently valid request IDs for at
        // least the 90-second TTL, even if many peers are active.
        let i = rows
            .iter()
            .position(|r| r.status != "sending" && r.created.elapsed() > Duration::from_secs(90))
            .ok_or("busy")?;
        rows.remove(i);
    }
    Ok(())
}
impl Ledger {
    pub async fn submit(&self, wire: &Wire, sid: &str, id: &str, p: &V) -> Result<V> {
        let text = p["text"]
            .as_str()
            .filter(|s| !s.trim().is_empty() && s.chars().take(8001).count() <= 8000)
            .ok_or("invalid-text")?;
        let hash: [u8; 32] = Sha256::digest(text.as_bytes()).into();
        let key = (sid.to_string(), id.to_string());
        let _ticket = {
            let mut rows = lock(&self.0);
            if let Some(item) = rows.iter().find(|r| r.key == key) {
                if item.hash.is_some_and(|h| h != hash) {
                    return Err("request-conflict".into());
                }
                return Ok(item.reply());
            }
            let now = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_millis() as u64;
            if !p["expiresAt"]
                .as_u64()
                .is_some_and(|t| t > now && t - now <= 90000)
            {
                return Err("request-expired".into());
            }
            if !wire.ready() {
                return Err(AUTH.into());
            }
            room(&mut rows)?;
            rows.push_back(Item {
                key: key.clone(),
                hash: Some(hash),
                status: "sending",
                code: String::new(),
                created: Instant::now(),
            });
            Ticket {
                ledger: self,
                key: key.clone(),
            }
        };
        let result=wire.rpc("session/prompt",json!({"request":{
            "requestId":upstream(sid,id),"sessionId":sid,"mode":"queue","content":[{"type":"text","text":text}]
        }})).await;
        let mut rows = lock(&self.0);
        let item = rows
            .iter_mut()
            .find(|r| r.key == key)
            .ok_or_else(|| Error::new("no-receipt"))?;
        match result {
            Ok(value) if value["accepted"] == true => {
                item.status = "accepted";
                item.code.clear()
            }
            Ok(_) => {
                item.status = "uncertain";
                item.code = "no-receipt".to_owned()
            }
            Err(error) => {
                item.status = if error.uncertain {
                    "uncertain"
                } else {
                    "rejected"
                };
                item.code = error.code
            }
        }
        Ok(item.reply())
    }
    pub async fn check(&self, wire: &Wire, sid: &str, id: &str) -> Result<V> {
        let key = (sid.to_string(), id.to_string());
        {
            let mut rows = lock(&self.0);
            if let Some(item) = rows.iter().find(|r| r.key == key) {
                if item.status != "uncertain" {
                    return Ok(item.reply());
                }
            } else {
                room(&mut rows)?;
                rows.push_back(Item {
                    key: key.clone(),
                    hash: None,
                    status: "uncertain",
                    code: "no-receipt".into(),
                    created: Instant::now(),
                })
            }
        }
        let target = upstream(sid, id);
        let state = wire
            .rpc("session/state", json!({"request":{"sessionId":sid}}))
            .await?;
        let mut accepted = state["queue"]
            .as_array()
            .is_some_and(|rows| rows.iter().any(|row| row["rpcId"] == target));
        if !accepted {
            let page = wire
                .rpc(
                    "session/events",
                    json!({"request":view::history_request(sid,0)}),
                )
                .await?;
            accepted = page["records"].as_array().is_some_and(|rows| {
                rows.iter().any(|row| {
                    let event = &row["event"];
                    event["type"] == "user/message" && event["data"]["source"]["rpcId"] == target
                })
            });
        }
        let mut rows = lock(&self.0);
        let entry = rows.iter_mut().find(|r| r.key == key).ok_or("no-receipt")?;
        if accepted {
            entry.status = "accepted";
            entry.code.clear()
        }
        Ok(entry.reply())
    }
}
