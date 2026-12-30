# Starly Windows shell

The Win32 shell has no listener, browser, Python, .NET, installation or auto-updater. The main thread owns the window, fonts, tray icon, status tabs and QR pixels. It reuses the existing Starly icon. The worker side sees only a typed local handle and two bounded channels.

- channels(root, snapshot) -> (Console, Feed, Receiver<Value>). The supplied closure returns the local network snapshot plus questionStatus, questionRootAvailable, questionHook and dshReady. Do not expose this local view remotely.
- run_when_ready(console, background, callback) starts the message loop. The one-shot callback activates the queue and dispatcher only after native controls and the timer exist. Closing the window hides it to the tray if available. Explicitly confirmed exit sends request_exit and waits for the host to reply exit_ready.
- Feed::event accepts fixed-label activity metadata. Feed::reply(...).await is for local command responses and the shutdown barrier; these messages must not be silently dropped. Feed::flush batches sanitized log writes. Raw task text, endpoint secrets, pairing codes and fingerprints are never journaled.
- Gateway approval requires a displayed request and a person to compare fingerprints; it binds both device ID and public key. Token rotation, hook changes, gateway replacement and autostart changes require explicit confirmation. A hook change does not approve trust in Codex. Startup wraps the current-user Run value in a rollback guard until the configuration save succeeds.
- The clipboard is written only for an explicit local copy button. DeepSeek launch links are not persisted. No login or browser consent is automated.

Run **cargo test --offline --locked -j 1 --features interop** for the hidden-window (96/144/192 DPI) layout/event smoke test, synthetic QR encode/decode, isolated log rotation and startup-value formatting. The interop test uses the local development scanner to decode generated fixtures independently; omit the feature to run only native tests. Tests do not show a tray icon, write the clipboard/registry or launch Codex.
