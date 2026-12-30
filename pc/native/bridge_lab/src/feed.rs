//! A dedicated, read-only notification socket. Queue RPC and history work
//! never share the stream reader. Only public changes from fixture tasks enter.
use crate::{
    node::{field, now_ms, Hub},
    rpc::{self, Rpc},
    Result, V,
};
use std::{collections::BTreeMap, sync::Arc, time::Duration};
use tokio::time::{sleep, Instant};

struct Batch {
    rows: BTreeMap<String, Vec<V>>,
    size: usize,
    count: usize,
    awaiting_end: Option<(String, String)>,
}
impl Batch {
    async fn flush(&mut self, hub: &Hub) -> Result<()> {
        for (id, rows) in std::mem::take(&mut self.rows) {
            hub.tasks[&id].input(V::Array(rows)).await?;
        }
        self.size = 0;
        self.count = 0;
        self.awaiting_end = None;
        Ok(())
    }
    async fn receive(&mut self, hub: &Hub, mut msg: V) -> Result<()> {
        if msg.get("id").is_some() {
            return Ok(());
        }
        let t = field(&msg["params"], "threadId");
        let kind = field(&msg, "method");
        if !hub.tasks.contains_key(t)
            || !matches!(
                kind,
                "turn/started"
                    | "turn/completed"
                    | "thread/status/changed"
                    | "item/started"
                    | "item/completed"
                    | "item/agentMessage/delta"
            )
        {
            return Ok(());
        }
        let text_delta = kind == "item/agentMessage/delta";
        let final_message = kind == "item/completed"
            && msg["params"]["item"]["type"] == "agentMessage"
            && msg["params"]["item"]["phase"] == "final_answer";
        let turn = field(&msg["params"], "turnId");
        let joins_final = kind == "turn/completed"
            && self.awaiting_end.as_ref().is_some_and(|(id, last)| {
                id == t && (last == turn || last == field(&msg["params"]["turn"], "id"))
            });
        let owner = if final_message && !turn.is_empty() {
            Some((t.to_owned(), turn.to_owned()))
        } else {
            None
        };
        let t = t.to_owned();
        if (!joins_final && (!text_delta || self.awaiting_end.is_some()))
            || self.count >= 128
            || self.size >= 256 * 1024
        {
            self.flush(hub).await?;
        }
        self.awaiting_end = owner;
        if !msg["now"].is_u64() {
            msg["now"] = (now_ms() / 1000).into();
        }
        self.size += field(&msg["params"], "delta").len();
        self.rows.entry(t).or_default().push(msg);
        self.count += 1;
        if !text_delta && self.awaiting_end.is_none() {
            self.flush(hub).await?;
        }
        Ok(())
    }
}
async fn listen(hub: &Hub, rpc: &mut Rpc) -> Result<()> {
    let mut ws = rpc.open().await?;
    for task in hub.tasks.values() {
        task.invalidate().await;
    }
    let mut batch = Batch {
        rows: BTreeMap::new(),
        count: 0,
        size: 0,
        awaiting_end: None,
    };
    let mut deadline = Instant::now();
    loop {
        tokio::select! {
            biased;
            _=tokio::time::sleep_until(deadline), if batch.count>0 =>batch.flush(hub).await?,
            packet=rpc::read(&mut ws)=>{
                let Ok(msg)=packet else{batch.flush(hub).await?;return Err("feed lost");};
                if batch.count==0{deadline=Instant::now()+Duration::from_millis(80);}
                batch.receive(hub,msg).await?;
                if batch.awaiting_end.is_some(){
                    // Let an immediately adjacent turn/completed carry the final
                    // text once. No waiting for subsequent tools or a slow turn.
                    deadline=Instant::now()+Duration::from_millis(12);
                }
            }
        }
    }
}
pub fn start(hub: Arc<Hub>, mut rpc: Rpc) {
    tokio::spawn(async move {
        let mut delay = 250;
        loop {
            let start = Instant::now();
            let _ = listen(&hub, &mut rpc).await;

            if start.elapsed() > Duration::from_secs(10) {
                delay = 250;
            }
            sleep(Duration::from_millis(delay)).await;
            delay = (delay * 2).min(8000);
        }
    });
}
