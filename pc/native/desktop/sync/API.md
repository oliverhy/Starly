# starly_sync integration contract

The Windows x64 crate is a library, not a service entrypoint. Construct inside a running Tokio runtime.
`Value` is `serde_json::Value`. The home argument is the local Codex data directory, **not** the Windows user or Starly data directory.

- `Service::new(home: PathBuf, output: tokio::sync::mpsc::Sender<(String, Value)>) -> Service`; cloned handles share state; output is addressed to a per-connection opaque peer key, never a phone ID or global broadcast.
- `pub fn handles(kind: &str) -> bool` checks the request type. `service.handle(peer: &str, packet: Value).await -> bool` returns false for unknown routes. Launch as independent read tasks so cancellation is not blocked behind history I/O.
- `service.disconnect(peer: &str)` retires outstanding reads, watches and per-peer delta state; `service.native_event(method: &str, params: Value)` accepts trusted App Server event input only, never a phone command.
- `service.rollout_path(thread_id: &str).await -> Option<PathBuf>`, `service.summary(thread_id: &str).await -> Option<Value>`.
- `service.workspace_roots().await -> Vec<PathBuf>` returns verified local directories from cached desktop summaries. `service.goal(thread_id).await -> Option<Value>` returns a fresh read-only goal; absent and unavailable both fail closed.
- `service.set_rpc(rpc: Rpc)`, where `Rpc = Arc<dyn Fn(String, Value) -> Pin<Box<dyn Future<Output=Result<Value,String>> + Send>> + Send + Sync>`. Only read-only methods: thread/list, thread/read, thread/turns/list, account/rateLimits/read, account/usage/read, model/list. The service has no write, resume or turn-start capability.
- `service.set_resource_mapper(mapper: ResourceMapper)`, where `ResourceMapper = Arc<dyn Fn(&str, Value) -> Option<Value> + Send + Sync>`. First argument is thread ID. Runs in a blocking reader, not the Tokio reactor. Returns the actual phone-facing resource card (without private paths) or None for an unavailable resource. Inline ranges are validated by sync. Registration must not read/decode the full attachment in this callback.
- `service.set_capabilities(fields: Value)` merges server feature flags into snapshots. Host should provide enablement based on actual backends.
- `service.session_id() -> String` stable for this service lifetime. `service.set_private(peer: &str, verified: bool)` **must** be set true only on a paired LAN device or verified non-revoked end-to-end peer; defaults false. Controls private activity details and per-device file staging.

Routes: codex_watch (empty threadId to unwatch), codex_thread_request, codex_thread_read_cancel, codex_snapshot_request, codex_metrics_request, codex_activity_detail_request. Main responses: codex_snapshot, codex_thread, codex_metrics, codex_activity_detail, error; unsolicited events: codex_task_delta and codex_event. The embedding host handles mutations, resource transfers, approval/queue snapshots and DeepSeek routes.

Additional integration points:
- Call `set_push(peer, false)` **before** servicing any RTC read: no implicit watch, unsolicited catalog, text preview or stream on the restricted connection.
- `set_frame_mapper(FrameMapper)` registers a `Fn(Value)->Value` for the **thread detail only**, after resource projection. `restore_frame(peer, thread, anchor).await -> bool` checks the watch binding and reprocesses only that local anchor. `watching(peer,thread)` and `desktop_watches()` expose explicit watcher state.
- `recent_rollouts().await -> Vec<(String,PathBuf)>` performs a bounded, four-second cached read for desktop questions, then applies the same local authorization and path checks, at most 32 active (not archived) entries.
- `settings_applied(thread,value)` records a confirmed engine readback; `set_settings_probe(SettingsProbe)` accepts an optional asynchronous **read-only** settings probe by String thread ID. Neither may reclaim a writer. A temporal preference never becomes a reported historical turn setting.
- `set_desktop_probe(DesktopProbe)` accepts an asynchronous String task ID -> Option<String> read from the current desktop page only. Display-only codex_desktop_stream updates require a desktopStreaming watch and active task without recent native output; no updates enter history, replay or telemetry.
- `counters()` separates actual page seeks and index scan bytes. Summary list monitoring inspects up to 32 recent sources and never reads a JSONL body unless the file changed (or a watcher explicitly requested it). `codex_catalog` carries asynchronous account/model data, separately from the low-latency task list.

## Delivery and ordering

- `codex_snapshot` contains `listSource: "app-server" | "local-db"`. If neither read succeeds, it retains capability flags, sets `available:false`, and does not advance the list counter. Treat this as an outage, not a new empty list.
- With `historyMode:"text"`, `acceptFirstPreview:true`, no cursor and a nonempty request ID, a slow disk read can send an unsequenced text `codex_thread_preview` after 80 ms. An active server read can also send a projected local `page` after 160 ms. Both use `previewFor` and `threadId`: neither consumes the request ID, increments any cursor, confirms a send, nor replaces the authoritative `codex_thread`. Local data is sufficient if the active native overlay has not returned 900 ms after disk completion. Background polling does not perform RPC.
- The default and maximum page size is 15. The durable and native history cursor namespaces are `rollout:` and `native:`. Read the newest `contextCursor` for a gap of tool rows inside a sparse text page. Never reuse a history or content cursor as an execution receipt.
- Push delivery requires the per-connection epoch and its current watch. A watch switch retires outstanding reads to other tasks. RTC remains request/response only; its read cannot consume another viewer's pending disk update. For incremental replay the original `contentSession` and `afterContentSequence` must match a retained, uninterrupted journal chain; otherwise a fresh page is sent.
- Only a genuine `codex_event` with `params.liveTurn:true`, nonempty thread and turn IDs, and explicit terminal `params.status` is eligible for engine terminal receipts. A status hint inferred from a list or missing writer is not such a receipt.

## Task telemetry limits

Telemetry reads at most the last 4 MiB at a cold start. It retains 48 task summaries, of which up to six can keep at most 3,072 reduced facts each (offsets, timestamps, counts, setting labels and turn/response IDs; not tool output, prompts or image bytes). The steady path checks metadata/handle identity only and does not reparse unchanged JSONL. The local SQLite fallback is keyed by the database and its WAL version. A valid append reuses complete lines after checking file identity, prefix edge digests and the most recent settings, context and usage anchors. Partial final records never count. Truncation, object rotation, oversized anchors or changed probes force a fresh bounded read. These probes optimize ordinary append-only logs; they are **not** an integrity proof against arbitrary same-size and same-timestamp edits to unsampled bytes.

The synthetic long-task test reports the size of the parsed suffix, excluding filesystem metadata and bounded validation samples. It does not claim physical I/O savings measured on the user's disk. No telemetry cache or file index is persisted.

## Private resource boundary

No arbitrary client path should enter this callback. Only project approved metadata to phones. Mapper must enforce the original file and visualization policies independently, verify regular local files at open time, and bind IDs to thread and resource version:

- `{kind:"file"|"image"|"visualization", localPath, title, name, line?, previewUnavailableReason?, inlineRanges?}` is a local path derived from visible Markdown or a scoped visualization directive. Titles are untrusted. File extension, size and type come from the actual file. A visualization must stay below CODEX_HOME/visualizations and match this thread.
- `{kind:"image", title, name, mimeType, size, rolloutPath, rolloutOffset, rolloutHash, imageIndex}` is an embedded tool-result image. Offset is a byte offset to a complete JSONL line; hash is hex SHA-256 of the line without newline; imageIndex is the zero-based output block, including preceding non-image blocks. Validate path, digest and image bounds before decoding. Return thumbnail metadata (hasThumbnail, version, resourceId) for supported images.
- Web, inline image and unavailable cards are handled directly by sync. Optional inlineRanges entries are UTF-16 offsets and lengths, kind "link" or "image", with imageIndex for image entries. Sync only forwards valid spans.
- For local images with `showInline:true` or `{kind:"embeddedPreview",source:"data:image/…"}`, the mapper can return a validated `_inlineImage` preview. This private transfer field is consumed before serialization. The frame mapper may separately replace heavy data URIs in the projected messages with opaque, versioned frame references.
- Output card fields mirror `_phone_resource` in starly_bridge.py: kind, title, resourceId, name, mimeType, size, downloadable, previewProtocol, previewKind, version, hasThumbnail, line, unavailableReason, previewUnavailableReason and inlineRanges. Path, digest, file pointer, local ID and staging metadata are private and must never be returned as custom fields.
