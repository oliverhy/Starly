//! Fast list projection and quota cache. Optional account RPC failures never
//! invalidate a successful list or trigger a retry of an unrelated writer.
use crate::{json, list, s, valid_id, Result, Rpc, V};
use std::{
    collections::HashSet,
    time::{Duration, Instant},
};
use tokio::time::timeout;
pub fn stamp(v: &V) -> i64 {
    v.as_i64()
        .or_else(|| v.as_str()?.parse::<i64>().ok())
        .unwrap_or_default()
}
pub fn normalize(v: &V) -> V {
    let cwd = s(v, "cwd");
    let label = ["name", "title"]
        .iter()
        .map(|k| s(v, k).trim())
        .find(|x| !x.is_empty() && !x.contains('\u{fffd}'))
        .unwrap_or_else(|| {
            cwd.trim_end_matches(['\\', '/'])
                .rsplit(['\\', '/'])
                .next()
                .filter(|t| !t.is_empty())
                .unwrap_or("Codex 任务")
        });
    let preview = s(v, "preview").trim();
    let status = v["status"].as_str().unwrap_or(s(&v["status"], "type"));
    json!({"id":s(v,"id"), "cwd":cwd,"title":label.chars().take(80).collect::<String>(),
        "status":if status.is_empty(){"notLoaded"}else{status},
        "archived":v["archived"]==true,
        "preview":if preview.contains('\u{fffd}'){String::new()}else{preview.chars().take(180).collect::<String>()},
        "updatedAt":stamp(&v["updatedAt"])})
}
pub async fn call(rpc: &Rpc, method: &str, params: V) -> Result<V> {
    if !matches!(
        method,
        "thread/list"
            | "thread/read"
            | "thread/turns/list"
            | "model/list"
            | "account/rateLimits/read"
            | "account/usage/read"
    ) {
        return Err("仅可读取任务");
    }
    timeout(Duration::from_secs(6), rpc(method.into(), params))
        .await
        .map_err(|_| "Codex 响应超时")?
        .map_err(|_| "Codex 服务暂不可用")
}
async fn page_list(rpc: &Rpc, archive: bool) -> Result<Vec<V>> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    let mut cursor = String::new();
    let mut modern = true;
    for _ in 0..100 {
        let mut params =
            json!({"limit":100,"archived":archive,"sortKey":"updated_at","sortDirection":"desc"});
        if !cursor.is_empty() {
            params["cursor"] = cursor.into()
        }
        let reply = if modern {
            let mut extended = params.clone();
            extended["sourceKinds"] = json!(["cli", "vscode", "appServer", "unknown"]);
            extended["useStateDbOnly"] = true.into();
            match rpc("thread/list".into(), extended).await {
                Ok(reply) => reply,
                Err(e)
                    if ["usestate", "unknown field", "invalid params"]
                        .iter()
                        .any(|t| e.to_ascii_lowercase().contains(t)) =>
                {
                    modern = false;
                    call(rpc, "thread/list", params).await?
                }
                Err(_) => return Err("服务列表暂不可用"),
            }
        } else {
            call(rpc, "thread/list", params).await?
        };
        let rows = reply["data"].as_array().ok_or("任务列表格式无效")?;
        if rows.len() > 10000 - out.len() {
            return Err("任务列表超出限制");
        }
        for v in rows {
            if !valid_id(s(v, "id")) {
                return Err("任务编号错误");
            }
            let source = format!(
                "{} {} {}",
                v["source"], v["threadSource"], v["thread_source"]
            )
            .to_ascii_lowercase();
            if source.contains("subagent")
                || source.contains("sub_agent")
                || source.contains("guardian_review")
                || source.contains("guardianreview")
            {
                continue;
            }
            let mut row = normalize(v);
            row["archived"] = archive.into();
            out.push(row)
        }
        cursor = s(&reply, "nextCursor").to_owned();
        if cursor.is_empty() {
            return Ok(out);
        }
        if !seen.insert(cursor.clone()) {
            return Err("重复任务游标");
        }
    }
    Err("任务分页超出限制")
}
pub async fn all(rpc: &Rpc, archived: bool) -> Result<Vec<V>> {
    let read = async {
        let mut data = if archived {
            let (mut active, old) = tokio::try_join!(page_list(rpc, false), page_list(rpc, true))?;
            active.extend(old);
            active
        } else {
            page_list(rpc, false).await?
        };
        let mut ids = HashSet::new();
        data.retain(|v| ids.insert(s(v, "id").to_owned()));
        Ok(data)
    };
    timeout(Duration::from_millis(2500), read)
        .await
        .map_err(|_| "读取任务超时")?
}
fn used(window: &V) -> Option<f64> {
    window.as_object().filter(|o| !o.is_empty())?;
    let raw = &window["usedPercent"];
    if raw.is_null() {
        return Some(0.0);
    }
    raw.as_f64()
        .or_else(|| raw.as_str()?.parse::<f64>().ok())
        .filter(|v| v.is_finite())
        .map(|v| v.clamp(0., 100.))
}
fn round(value: f64) -> f64 {
    (value * 10.0).round() / 10.0
}
pub fn account(rate: &V, usage: &V, models: &V) -> V {
    let limits = &rate["rateLimits"];
    let primary = &limits["primary"];
    let secondary = &limits["secondary"];
    let used_pct = used(primary);
    let valid = [primary, secondary].iter().all(|w| {
        w.as_object()
            .is_none_or(|o| o.is_empty() || used(w).is_some())
    });
    let credits = rate.get("credits").unwrap_or(&limits["credits"]);
    let resets = rate
        .get("rateLimitResetCredits")
        .unwrap_or(&limits["rateLimitResetCredits"]);
    let summary = usage
        .get("usage")
        .filter(|v| v.is_object())
        .or_else(|| usage.get("summary").filter(|v| v.is_object()))
        .unwrap_or(usage);
    json!({"quota":{
        "remainingPercent":used_pct.map_or(-1.0,|x|round(100.0-x)), "usedPercent":used_pct.map_or(-1.0,round),
        "resetAt":stamp(&primary["resetsAt"]),"windowMinutes":stamp(&primary["windowDurationMins"]),
        "secondaryRemainingPercent":used(secondary).map_or(-1.0,|x|round(100.0-x)),
        "secondaryResetAt":stamp(&secondary["resetsAt"]),"plan":rate.get("planType").and_then(V::as_str).unwrap_or(s(limits,"planType")),
        "credits":credits.get("balance").filter(|v|v.is_string()||v.is_number()).map(|v|v.as_str().map(str::to_owned).unwrap_or_else(||v.to_string())).unwrap_or_default(),
        "resetCredits":if resets.as_object().is_some_and(|m|!m.is_empty()){list(resets,"credits").len() as i64}else{-1},
        "lifetimeTokens":stamp(&summary["lifetimeTokens"])},
        "quotaUpdated":(valid && [rate,usage].iter().any(|v|v.as_object().is_some_and(|m|!m.is_empty()))),
        "modelsUpdated":models["data"].is_array(),
        "models":list(models,"data").iter().filter(|m|m.is_object()&&m["hidden"]!=true).collect::<Vec<_>>()})
}
#[derive(Default)]
pub struct Cache {
    entries: [Option<(Instant, V)>; 3],
}
impl Cache {
    pub fn fields(&self) -> V {
        let get = |i: usize| self.entries[i].as_ref().map_or(&V::Null, |v| &v.1);
        account(get(0), get(1), get(2))
    }
    pub fn due(&self) -> [bool; 3] {
        std::array::from_fn(|idx| {
            self.entries[idx]
                .as_ref()
                .is_none_or(|(t, _)| t.elapsed().as_secs() >= if idx == 2 { 300 } else { 60 })
        })
    }
    pub fn commit(&mut self, values: [Option<V>; 3]) {
        for (slot, entry) in self.entries.iter_mut().zip(values) {
            if let Some(v) = entry {
                *slot = Some((Instant::now(), v))
            }
        }
    }
}
pub async fn request(rpc: &Rpc, due: [bool; 3]) -> [Option<V>; 3] {
    let read = |idx: usize, method: &'static str, args: V| async move {
        if due[idx] {
            call(rpc, method, args).await.ok()
        } else {
            None
        }
    };
    let (rate, usage, models) = tokio::join!(
        read(0, "account/rateLimits/read", json!({})),
        read(1, "account/usage/read", json!({})),
        read(2, "model/list", json!({"limit":50,"includeHidden":false}))
    );
    [rate, usage, models]
}
