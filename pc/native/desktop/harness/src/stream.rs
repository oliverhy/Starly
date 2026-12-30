//! Per-peer ordered stream. Exactly one owner of revision and the pending
//! coalescing buffer; an independent future reads display-only model routes.
use crate::{field, json, service::Sink, view, wire::Wire, Arc, Error, Result, MAX_TEXT, V};
use std::{future::Future, pin::Pin};
use tokio::time::{Duration, Instant};

struct Current {
    name: String,
    last: i64,
    end_seq: i64,
    revision: u64,
    length: usize,
    truncated: bool,
    staged: String,
    flush: Option<Instant>,
    model: V,
    model_after: i64,
}
impl Current {
    fn new() -> Self {
        Self {
            name: String::new(),
            last: -1,
            end_seq: 0,
            revision: 0,
            length: 0,
            truncated: false,
            staged: String::new(),
            flush: None,
            model: view::unavailable(-1),
            model_after: -1,
        }
    }
    async fn push(&mut self, sink: &Sink, mut packet: V) -> Result<()> {
        self.revision += 1;
        packet["revision"] = self.revision.into();
        sink.push(packet).await
    }
    async fn publish(&mut self, sink: &Sink) -> Result<()> {
        if self.flush.take().is_none() {
            return Ok(());
        }
        let body = std::mem::take(&mut self.staged);
        self.push(
            sink,
            json!({"type":"dsh_delta","text":body,"attempt":self.name,"truncated":self.truncated}),
        )
        .await
    }

    async fn snapshot(&mut self, sink: &Sink, frame: &V) -> Result<bool> {
        let base = &frame["assistantStream"]["activeAttempt"];
        let name = field(base, "attemptId");
        if name.len() > 512 {
            return Err("stream-ended".into());
        }
        let index = match base.get("nextIndex") {
            None => -1,
            Some(n) => {
                n.as_i64()
                    .filter(|n| (0..view::TOP).contains(n))
                    .ok_or("stream-gap")?
                    - 1
            }
        };
        if !name.is_empty() && name == self.name && index < self.last {
            return Ok(false);
        }
        self.flush = None;
        self.staged.clear();
        self.name = name.into();
        self.last = index;
        let live = if name.is_empty() {
            String::new()
        } else {
            view::compact(&base["stream"])
        };
        let visible = view::cut(&live, MAX_TEXT);
        self.length = visible.chars().count();
        self.truncated = visible.len() < live.len();
        self.model = view::model(&frame["projections"]);
        let mut packet = view::history(frame);
        if let Some(last) = packet["messages"]
            .as_array()
            .and_then(|v| v.last())
            .and_then(|row| view::seq(&row["seq"]))
        {
            self.end_seq = self.end_seq.max(last)
        }
        packet["type"] = "dsh_snapshot".into();
        packet["attempt"] = name.into();
        packet["live"] = visible.into();
        packet["truncated"] = self.truncated.into();
        packet["modelSelection"] = self.model.clone();
        self.push(sink, packet).await?;
        Ok(true)
    }
    async fn live(&mut self, sink: &Sink, frame: &V) -> Result<()> {
        let name = field(frame, "attemptId");
        if name.is_empty() || name.len() > 512 {
            return Ok(());
        }
        match field(frame, "type") {
            "start" if name != self.name => {
                self.publish(sink).await?;
                self.name = name.into();
                self.length = 0;
                self.truncated = false;
                self.last = -1;
                self.push(sink, json!({"type":"dsh_live_start","attempt":name}))
                    .await?;
            }
            "chunk" if name == self.name => {
                let Some(index) = frame["index"].as_i64().filter(|n| *n > self.last) else {
                    return Ok(());
                };
                if index != self.last + 1 || index >= view::TOP {
                    return Err("stream-gap".into());
                }
                self.last = index;
                // Count all chunks (including private kinds) for gap checks.
                let chunk = &frame["chunk"];
                let text = field(chunk, "text");
                if chunk["type"] == "text-delta" && !text.is_empty() && !self.truncated {
                    let delta = view::cut(text, MAX_TEXT - self.length);
                    self.truncated = delta.len() < text.len();
                    self.length += delta.chars().count();
                    self.staged.push_str(delta);
                    self.flush
                        .get_or_insert_with(|| Instant::now() + Duration::from_millis(50));
                }
            }
            "end" if name == self.name => {
                self.publish(sink).await?;
                if frame["outcome"]["eventType"] != "assistant/message" {
                    self.push(sink, json!({"type":"dsh_live_end","attempt":name}))
                        .await?;
                    self.name.clear();
                }
            }
            _ => (),
        }
        Ok(())
    }
    async fn event(&mut self, sink: &Sink, event: &V) -> Result<()> {
        let Some(seq) = view::seq(&event["seq"]) else {
            return Ok(());
        };
        let kind = field(event, "type");
        if matches!(kind, "model/selection" | "request/header")
            && self.model["asOfSeq"].as_i64().unwrap_or(-1) < seq
        {
            self.model_after = self.model_after.max(seq);
        }
        let completed = kind == "assistant/message" && seq > self.end_seq;
        if let Some(row) = view::transcript(event) {
            self.publish(sink).await?;
            self.end_seq = self.end_seq.max(seq);
            let marker = if completed { self.name.as_str() } else { "" };
            self.push(
                sink,
                json!({"type":"dsh_message","message":row,"settles":marker}),
            )
            .await?;
        } else if completed && !self.name.is_empty() {
            self.publish(sink).await?;
            self.push(sink, json!({"type":"dsh_live_end","attempt":self.name}))
                .await?;
        }
        if completed {
            self.end_seq = seq;
            self.name.clear()
        }
        Ok(())
    }
}

type Projection = Pin<Box<dyn Future<Output = V> + Send>>;
fn read_model(wire: Arc<Wire>, sid: String, after: i64) -> Projection {
    Box::pin(async move {
        if let Ok(value) = wire
            .rpc("session/projections", json!({"request":{"sessionId":sid}}))
            .await
        {
            if value["kind"] == "sequenced" {
                let projection = view::model(&value);
                if projection["asOfSeq"].as_i64().unwrap_or(-1) >= after {
                    return projection;
                }
            }
        }
        view::unavailable(after)
    })
}
async fn wait(at: Option<Instant>) {
    match at {
        Some(when) => tokio::time::sleep_until(when).await,
        None => std::future::pending().await,
    }
}
async fn pump(wire: Arc<Wire>, sink: &Sink, current: &mut Current) -> Result<()> {
    let mut stream = wire.follow(&sink.sid)?;
    let mut startup = Some(Instant::now() + Duration::from_secs(10));
    let mut model: Option<Projection> = None;
    loop {
        if model.is_none() && current.model["asOfSeq"].as_i64().unwrap_or(-1) < current.model_after
        {
            model = Some(read_model(
                wire.clone(),
                sink.sid.clone(),
                current.model_after,
            ));
        }
        tokio::select! {
            biased;
            _=wait(startup)=>return Err("stream-ended".into()),
            _=wait(current.flush)=>current.publish(sink).await?,
            value=stream.next()=>{
                let value=value?;
                match field(&value,"type"){
                    "snapshot"=>{
                        if current.snapshot(sink,&value).await?{
                            startup=None;
                            if current.model["asOfSeq"].as_i64().unwrap_or(-1)>=current.model_after{model=None;}
                        }
                    }
                    "assistant-stream"=>current.live(sink,&value["frame"]).await?,
                    "event"=>current.event(sink,&value["event"]).await?,
                    _=>()
                }
            }
            updated=async{model.as_mut().expect("guarded").await},if model.is_some()=>{
                model=None;
                if updated["asOfSeq"].as_i64().unwrap_or(-1)<current.model_after.max(current.model["asOfSeq"].as_i64().unwrap_or(-1)){continue}
                let changed=updated["next"]!=current.model["next"]||updated["lastUsed"]!=current.model["lastUsed"];
                current.model=updated;
                if changed{
                    // Metadata must never advance the text revision.
                    sink.push(json!({"type":"dsh_model","modelSelection":current.model})).await?;
                }
            }
        }
    }
}
pub async fn run(wire: Arc<Wire>, sink: Sink) {
    let mut current = Current::new();
    let error = pump(wire, &sink, &mut current)
        .await
        .err()
        .unwrap_or_else(|| Error::new("stream-ended"));
    if error.code != "watch-ended" {
        let _ = current
            .push(&sink, json!({"type":"dsh_stream_closed","code":error.code}))
            .await;
    }
    sink.finish();
}
