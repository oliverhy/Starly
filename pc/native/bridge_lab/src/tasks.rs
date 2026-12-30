//! Persistent, bounded task workers. Each file is read only by its own worker;
//! a cold scan never occupies the network runtime or the queue serializer.
use crate::node::{field, Bus};
use crate::{json, open, run, Engine, Result, V};
use std::sync::{Arc, Mutex};
use std::{collections::VecDeque, path::PathBuf, time::Duration};
use tokio::sync::{mpsc, oneshot};

const REPLAY_LIMIT: usize = 512 * 1024;
#[derive(Default)]
struct Replay {
    sequence: u64,
    bytes: usize,
    items: VecDeque<(u64, Vec<u8>)>,
}
impl Replay {
    fn reset(&mut self) {
        self.sequence += 1;
        self.items.clear();
        self.bytes = 0;
    }
    fn append(&mut self, mut delta: V) -> V {
        delta["contentBase"] = self.sequence.into();
        self.sequence += 1;
        delta["contentSequence"] = self.sequence.into();
        let raw = serde_json::to_vec(&delta).unwrap();
        self.bytes += raw.len();
        self.items.push_back((self.sequence, raw));
        while self.items.len() > 64 || self.bytes > REPLAY_LIMIT {
            self.bytes -= self.items.pop_front().unwrap().1.len();
        }
        delta
    }
    fn after(&self, at: u64) -> Option<Vec<V>> {
        if at == 0 || at > self.sequence {
            return None;
        }
        let mut cursor = at;
        let mut result = Vec::new();
        for (seq, raw) in &self.items {
            if *seq <= at {
                continue;
            }
            let delta: V = serde_json::from_slice(raw).ok()?;
            if delta["contentBase"] != cursor {
                return None;
            }
            cursor = *seq;
            result.push(delta);
        }
        (cursor == self.sequence).then_some(result)
    }
}

enum Work {
    Invalidate,
    Read(V, oneshot::Sender<Result<V>>),
    Batch(V),
    Refresh,
}

pub struct Task {
    pub id: String,
    pub path: PathBuf,
    work: mpsc::Sender<Work>,
    summary: Arc<Mutex<V>>,
}
impl Task {
    pub fn summary(&self) -> V {
        self.summary.lock().unwrap().clone()
    }
    pub fn start(
        id: String,
        title: String,
        path: PathBuf,
        session: String,
        bus: Bus,
    ) -> Result<Self> {
        let engine = open(&path)?;
        let summary = Arc::new(Mutex::new(
            json!({"id":id,"title":title,"status":"unknown","syncSession":session}),
        ));
        let (work, mut rx) = mpsc::channel(24);
        let mut timeline = Timeline {
            summary: summary.clone(),
            id: id.clone(),
            title,
            session,
            engine,
            live: false,
            high: None,
            revision: 1,
            replay: Replay::default(),
        };
        std::thread::Builder::new().name("timeline".into()).spawn(move||{
            while let Some(event)=rx.blocking_recv(){
                match event{
                    Work::Invalidate=>{
                        if timeline.high.is_some()||timeline.live{
                            timeline.replay.reset();
                            timeline.revision+=1;
                            timeline.publish(&V::Null);
                            let _=bus.send(json!({"type":"codex_task_delta","thread":{
                                "id":timeline.id,"updateMode":"summary","revision":timeline.revision,
                                "syncSession":timeline.session,"contentSequence":timeline.replay.sequence}}));
                        }
                    }
                    Work::Read(req,out)=>{
                        if !out.is_closed(){let _=out.send(timeline.page(&req));}
                    }
                    Work::Batch(batch)=>{
                        match timeline.consume(batch) {
                            Ok(Some(push))=>{
                                timeline.publish(&push["thread"]);
                                let _=bus.send(push);
                            }
                            Ok(None)=>{},
                            Err(_)=>{timeline.replay.reset();}
                        }
                    }
                    Work::Refresh=>{
                        if timeline.refresh().unwrap_or(false){
                            timeline.publish(&V::Null);
                            let mut row=timeline.summary.lock().unwrap().clone();
                            row["updateMode"]="summary".into();
                            let _=bus.send(json!({"type":"codex_task_delta","thread":row}));
                        }
                    }
                }
            }
        }).map_err(|_|"worker")?;
        Ok(Self {
            summary,
            id,
            path,
            work,
        })
    }
    pub async fn page(&self, req: V) -> Result<V> {
        let (tx, rx) = oneshot::channel();
        self.work
            .try_send(Work::Read(req, tx))
            .map_err(|_| "task busy")?;
        tokio::time::timeout(Duration::from_secs(10), rx)
            .await
            .map_err(|_| "page timeout")?
            .map_err(|_| "worker stopped")?
    }
    pub async fn input(&self, events: V) -> Result<()> {
        self.work
            .send(Work::Batch(events))
            .await
            .map_err(|_| "worker stopped")
    }
    pub fn refresh(&self) -> bool {
        self.work.try_send(Work::Refresh).is_ok()
    }
    pub async fn invalidate(&self) {
        let _ = self.work.send(Work::Invalidate).await;
    }
}

struct Timeline {
    summary: Arc<Mutex<V>>,
    id: String,
    title: String,
    session: String,
    engine: Engine,
    live: bool,
    high: Option<u64>,
    revision: u64,
    replay: Replay,
}
impl Timeline {
    fn publish(&self, thread: &V) {
        let mut row = self.summary.lock().unwrap();
        for k in ["status", "activeTurnId", "updatedAt"] {
            if let Some(v) = thread.get(k) {
                row[k] = v.clone();
            }
        }
        row["revision"] = self.revision.into();
        row["contentSequence"] = self.replay.sequence.into();
    }
    fn refresh(&mut self) -> Result<bool> {
        let info = run(&mut self.engine, json!({"op":"refresh"}))?;
        let end = info["end"].as_u64().ok_or("invalid history")?;
        let prev = self.high.replace(end);
        let changed = prev != Some(end) || info["rebuild"] == true;
        if changed {
            if prev.is_some() && info["rebuild"] == true {
                run(&mut self.engine, json!({"op":"stream_reset"}))?;
                self.live = false;
            }
            self.replay.reset();
            self.revision += 1;
        }
        Ok(changed && prev.is_some())
    }
    fn consume(&mut self, batch: V) -> Result<Option<V>> {
        let rows = batch.as_array().ok_or("missing events")?;
        if rows.is_empty()
            || rows.len() > 128
            || rows.iter().any(|e| e["params"]["threadId"] != self.id)
        {
            return Err("mixed streams");
        }
        let mut delta =
            run(&mut self.engine, json!({"op":"stream","events":batch}))?["delta"].take();
        if delta.is_null() {
            return Ok(None);
        }
        self.live = true;
        self.revision += 1;
        delta["revision"] = self.revision.into();
        delta["syncSession"] = self.session.clone().into();
        delta["updateMode"] = "delta".into();
        Ok(Some(
            json!({"type":"codex_thread","thread":self.replay.append(delta)}),
        ))
    }

    fn page(&mut self, msg: &V) -> Result<V> {
        let cursor = field(msg, "beforeMessageId");
        let before = cursor.strip_prefix("rollout:").unwrap_or(cursor);
        if cursor.len() > 512 || (!cursor.is_empty() && before.is_empty()) {
            return Err("invalid cursor");
        }
        // The page operation already refreshes and validates the open file.
        // Only a replay or an active stream needs the separate preflight.
        let resume = before.is_empty()
            && msg["contentSession"] == self.session
            && msg["afterContentSequence"].is_u64();
        if self.live || resume {
            self.refresh()?;
        }
        if resume {
            if let Some((at, items)) = msg["afterContentSequence"]
                .as_u64()
                .and_then(|at| self.replay.after(at).map(|rows| (at, rows)))
            {
                return Ok(json!({"type":"codex_thread","id":msg["id"],"thread":{
                    "id":self.id,"updateMode":"replay","syncSession":self.session,
                    "contentBase":at,"contentSequence":self.replay.sequence},"contentReplay":items}));
            }
        }
        let mut result = run(
            &mut self.engine,
            json!({"op":"page","before":before,
            "limit":msg["limit"].as_u64().unwrap_or(15).clamp(1,100),
            "textHistory":msg["historyMode"]=="text","mergeLive":self.live && before.is_empty()}),
        )?;
        // A concurrent replacement between refresh and page must not
        // merge a stale stream into the replacement file.
        if result["rebuild"] == true || result["end"].as_u64() != self.high {
            self.high = result["end"].as_u64();
            self.replay.reset();
            self.revision += 1;
            if result["rebuild"] == true && self.live {
                run(&mut self.engine, json!({"op":"stream_reset"}))?;
                self.live = false;
                return Err("history changed; resync");
            }
        }
        let mut page = result["page"].take();
        page["id"] = self.id.clone().into();
        page["title"] = self.title.clone().into();
        page["revision"] = self.revision.into();
        page["syncSession"] = self.session.clone().into();
        if before.is_empty() {
            page["contentSequence"] = self.replay.sequence.into();
            self.publish(&page);
        }
        let mut packet = json!({"type":"codex_thread","id":msg["id"]});
        packet["thread"] = page;
        Ok(packet)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn replay_only_if_contiguous() {
        let mut r = Replay::default();
        r.reset();
        for _ in 0..65 {
            r.append(json!({}));
        }
        assert!(r.after(1).is_none());
        assert_eq!(r.after(2).unwrap().len(), 64);
        assert!(r.after(66).unwrap().is_empty());
        r.append(json!({"text":"x".repeat(REPLAY_LIMIT)}));
        assert!(r.after(66).is_none());
        r.append(json!({}));
        assert_eq!(r.after(67).unwrap().len(), 1);
        r.reset();
        assert!(r.after(68).is_none());
    }
}
