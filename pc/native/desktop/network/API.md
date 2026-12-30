# starly_net — PC assembly interface

Windows x64. No Python runtime. Paths refer to the directory containing config.json.
Use tokio multi-thread + I/O and timers. All Result error types below are String.

```rust
type QueueCheck = fn(&Path) -> Result<Value, String>; // Ok({queue:{},pending:0,unconfirmed:0,dedup:0})
Migration::inspect(root: &Path, queue_check: QueueCheck) -> Value;
Migration::confirm(root:&Path, queue_check: QueueCheck, local_prompt:impl FnOnce(&Value)->bool) -> Result<Migration,String>;
Migration::fresh(root:&Path, queue_check: QueueCheck, local_prompt:impl FnOnce(&Value)->bool) -> Result<Migration,String>;
migration.profile() -> Profile; // Clone; keep Migration alive until network.shutdown().await completes!
migration.verify() -> Result<(),String>; // immediately before preparing the initial queue reader
migration.mark_stopped() -> Result<(),String>; // after draining all services, before dropping the guard
Profile::create(root: &Path, port:u16) -> Result<Profile,String>; // explicit empty profile only, 0 for loopback test
profile.root() -> &Path;
profile.settings() -> Value; // camelCase settings only, no credentials
profile.sign_resource(identity:&[u8]) -> String; // legacy resource IDs, token remains local
protect_secret(value:&str) -> Result<String,String>;
unprotect_secret(value:&str) -> Result<String,String>;
Network::activate(migration:&Migration).await -> Result<(Network, tokio::sync::mpsc::Receiver<Event>),String>;
Network::start(profile:Profile,true).await -> Result<(Network, tokio::sync::mpsc::Receiver<Event>),String>; // isolated fixture only, false is rejected
network.send(&peer,packet:Value).await -> Result<(),String>;
network.is_current(&peer) -> bool; // reject stale routes, including during long transfers
network.retire(&peer); // disconnect only this stalled connection, preserve the pairing
network.control(packet:Value).await -> Result<(),String>; // GUI-only, never dispatch remote packets here
network.snapshot() -> Value; // GUI-only local pairing view; DO NOT log or send!
network.shutdown().await; // wait for workers BEFORE dropping Migration
enum Event { Connected(Peer), Disconnected(Peer), Message(Peer,Value), Status(Value) }
enum Route { Lan, Gateway, Rtc }
struct Peer {pub id:u64, pub device_id:String, pub route:Route, pub verified:bool, /* private */}
peer.finish(ok:bool); // once after dispatch, synchronous; explained below
```

Profile, Network, Peer are Clone + Send + Sync. Peer.id is a unique connection handle.
Network sends LAN hello. On Connected, dispatch initial snapshot and queue for LAN; initial queue only for Gateway. Do NOT push to Rtc, only respond to its requests. On Message complete the operation then call peer.finish(true) for accepted, durably queued or explicitly rejected requests, peer.finish(false) on transient handler failure. This prevents early acknowledgement of durable gateway sends. Detect stale connections by id. On Disconnected, clear application watches. Call network.shutdown() explicitly.

Status(Value) carries local-only {type,message?,...}; gateway_pairing_created (includes secret, sessionId, expiresAt), gateway_pairing_request (requestId, deviceId, publicKey, deviceFingerprint, bridgeFingerprint), gateway_pairing_approved, gateway_connected, gateway_disconnected, devices_changed, pairing_code_changed, error, server. Poll snapshot after status. Network snapshot contains {host,computer,port,pairingPort,pairingCode,pairingUri,gatewayUrl,gatewayPairingId,gatewayDeviceId,gatewayConnected,devices:[{deviceId,name,reportedName,online,lan,public,verified}],nativeQuestionsEnabled,autostartEnabled}. profile.settings() is a subset without pairingCode, pairingUri or devices.

Local controls (JSON using type):

- rotate_code; rotate_token (confirmed:true); rename_phone (deviceId,name); remove_phone (deviceId,public:bool).
- set_questions (enabled:bool), set_autostart (enabled:bool; config only, OS changes belong to GUI).
- gateway_pairing_create; gateway_pairing_decision (requestId,approved:bool,deviceId,publicKey). Only after human confirmation!
- gateway_configure (url,pairingId,token,confirmed:bool); gateway_disable (confirmed:true). Requires explicit confirmation for gateway/identity changes.

Network handles reported phone names from traffic. Does not hijack app business messages.

## Ownership and durability

Only activate() may bind the production listener. It obtains a profile reservation, binds the original TCP port, verifies config/queue revisions again, and records the approved binary + identity before starting the acceptors. The owner retains the old Windows singleton until the host and helpers have stopped. New profiles and migrations require a local prompt; an accepted restart bypasses it only for the same executable and identity. After a normal shutdown, the owner fingerprints only config.json and codex_queue.json (including absence of a queue). Changes by another writer require a new explicit handoff; the log and local helper IPC endpoint are not inputs. The file fingerprints are not evaluated on each frame. A forced close instead leaves an active marker and uses the engine's ordinary reconciliation/no-replay path.

For local regressions run cargo test --locked --offline -j 1 --features interop. Only these interoperability tests use a development interpreter to load the previous implementation against generated temporary identities. Neither the application nor its package needs that interpreter.
