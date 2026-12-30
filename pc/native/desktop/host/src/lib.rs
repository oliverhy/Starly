//! Shared desktop host and authenticated phone dispatcher.
use serde_json::{json, Value as V};
use starly_engine::{Engine, Event as EngineEvent};
use starly_media::Service as Media;
use starly_net::{Event as NetEvent, Network, Peer, Profile, Route};
use starly_sync::Service as Reader;
use std::{collections::HashMap, path::Path, sync::Arc, time::Duration};
use tokio::{
    sync::{mpsc, watch, Mutex, Semaphore},
    task::JoinSet,
    time::timeout,
};

#[cfg(feature = "qa")]
mod qa;
#[cfg(feature = "qa")]
pub use qa::Lab;
#[cfg(feature = "desktop")]
mod desktop;
mod router;
#[cfg(feature = "desktop")]
pub use desktop::entry;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    Production,
    #[cfg(feature = "qa")]
    ReadFixture,
    #[cfg(feature = "qa")]
    QueueFixture,
}

impl Mode {
    fn live(self) -> bool {
        self == Self::Production
    }
    fn mutable(self) -> bool {
        #[cfg(feature = "qa")]
        if self == Self::ReadFixture {
            return false;
        }
        true
    }
}
fn field<'a>(p: &'a V, key: &str) -> &'a str {
    p[key].as_str().unwrap_or("")
}
fn error(packet: &V, msg: &str) -> V {
    json!({"type":"error","operation":field(packet,"type"),"id":field(packet,"id"),"message":msg})
}
type Addressed = (String, V);
fn capabilities(cfg: &V, mode: Mode) -> V {
    let live = mode.live();
    json!({"codexMetrics":true,"syncProtocol":2,
        "nativeSettings":u8::from(live),"codexPrediction":live,"dshProtocol":u8::from(live),"dshHost":cfg["gatewayDeviceId"],
        "resourceReadControl":1,"imageChunkUpload":mode.mutable(),"imageBatchLimit":9,
        "imagePreupload":mode.mutable(),"fileStage":u8::from(mode.mutable()),"nativeQueueImages":mode.mutable()})
}

struct App {
    mode: Mode,
    network: Network,
    reader: Reader,
    media: Media,
    engine: Engine,
    #[cfg(feature = "desktop")]
    live: Option<desktop::Live>,
    permits: Arc<Semaphore>,
}

struct Runtime {
    network: Network,
    engine: Engine,
    #[cfg(feature = "desktop")]
    desktop: Option<desktop::Owner>,
    #[cfg(feature = "desktop")]
    activate: Option<tokio::sync::oneshot::Sender<()>>,
    stop: watch::Sender<bool>,
    jobs: Mutex<JoinSet<()>>,
}
impl Runtime {
    async fn start(
        profile: Profile,
        home: &Path,
        mode: Mode,
        owner: Option<&starly_net::Migration>,
    ) -> Result<Self, String> {
        let live = mode.live();
        if live != owner.is_some() || live && !cfg!(feature = "desktop") {
            return Err("缺少本机接管凭据".into());
        }
        if let Some(migration) = owner {
            migration.verify()?;
        }
        // The queue may recover the shared daemon only through the managed
        // binary. A desktop CLI selected by a user is a separate backend.
        let codex = live
            .then(|| home.join("packages/app-server-daemon/current/bin/codex.exe"))
            .filter(|p| p.is_file());
        let cfg = profile.settings();
        let (engine, events) = Engine::open(
            profile.root(),
            home,
            codex,
            live && cfg["nativeQuestionsEnabled"] == true,
        )?;
        let (output, frames) = mpsc::channel::<Addressed>(64);
        let reader = Reader::new(home.to_owned(), output.clone());
        engine.set_session(reader.session_id());
        let signer = profile.clone();
        let media = Media::with_signer(
            home.to_owned(),
            profile.root().join("phone_attachments"),
            Arc::new(move |bytes| signer.sign_resource(bytes)),
            output.clone(),
        );
        reader.set_resource_mapper(media.resource_mapper());
        reader.set_frame_mapper(media.frame_mapper());
        reader.set_capabilities(capabilities(&cfg, mode));
        let (network, requests) = if let Some(migration) = owner {
            Network::activate(migration).await?
        } else {
            Network::start(profile.clone(), true).await?
        };
        let (stop, done) = watch::channel(false);
        let mut jobs = JoinSet::new();
        #[cfg(feature = "desktop")]
        let (managed, side) = if live {
            let (o, s) = desktop::attach(
                home,
                &profile,
                &engine,
                &network,
                &reader,
                output,
                &mut jobs,
                done.clone(),
            );
            (Some(o), Some(s))
        } else {
            (None, None)
        };
        let app = Arc::new(App {
            mode,
            reader,
            media,
            engine: engine.clone(),
            network: network.clone(),
            #[cfg(feature = "desktop")]
            live: side,
            permits: Arc::new(Semaphore::new(64)),
        });
        let weak = Arc::downgrade(&app);
        engine.set_rollout(Arc::new(move |id| {
            let current = weak.upgrade();
            Box::pin(async move { current?.reader.rollout_path(&id).await })
        }));
        let weak = Arc::downgrade(&app);
        app.media
            .set_restore(Arc::new(move |peer, thread, message| {
                let current = weak.upgrade();
                Box::pin(async move {
                    if let Some(app) = current {
                        app.reader.restore_frame(&peer, &thread, &message).await
                    } else {
                        false
                    }
                })
            }));
        let weak = Arc::downgrade(&app);
        app.media.set_protected_files(Arc::new(move || {
            let current = weak.upgrade();
            Box::pin(async move {
                if let Some(app) = current {
                    app.engine.protected_files().await
                } else {
                    Vec::new()
                }
            })
        }));
        let weak = Arc::downgrade(&app);
        engine.set_recent(Arc::new(move || {
            let current = weak.upgrade();
            Box::pin(async move {
                if let Some(app) = current {
                    app.reader.recent_rollouts().await
                } else {
                    Vec::new()
                }
            })
        }));
        let (activate, ready) = tokio::sync::oneshot::channel::<()>();
        #[cfg(not(feature = "desktop"))]
        drop(activate);
        jobs.spawn(async move {
            if live {
                let mut early = done.clone();
                tokio::select! {
                    biased;
                    _=early.changed()=>return,
                    signal=ready=>if signal.is_err(){return;},
                }
                app.engine.start();
            }
            router::run(app, requests, events, frames, done).await;
        });
        Ok(Self {
            network,
            engine,
            stop,
            jobs: Mutex::new(jobs),
            #[cfg(feature = "desktop")]
            activate: live.then_some(activate),
            #[cfg(feature = "desktop")]
            desktop: managed,
        })
    }
    async fn shutdown(&self) {
        let mut jobs = self.jobs.lock().await;
        if jobs.is_empty() {
            return;
        }
        self.stop.send_replace(true);
        self.network.shutdown().await;
        if timeout(Duration::from_secs(5), async {
            while jobs.join_next().await.is_some() {}
        })
        .await
        .is_err()
        {
            jobs.shutdown().await;
        }
        self.engine.shutdown().await;
        #[cfg(feature = "desktop")]
        if let Some(owner) = &self.desktop {
            owner.shutdown().await;
        }
    }
}
impl Drop for Runtime {
    fn drop(&mut self) {
        self.stop.send_replace(true);
    }
}
