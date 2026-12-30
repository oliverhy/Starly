# Starly native host

The Windows x64 program uses the **desktop** Cargo feature alone. Service entry accepts no arguments, or --background for an already approved installation. The binary never accepts custom profiles, URLs, tokens or a bypass flag. The release command (from the project root) is:

    & ./pc/native/desktop/host/build.ps1

The build uses locked offline dependencies, one Cargo job and static MSVC CRT linking, embeds Windows version resources and the icon, stages only three native executables plus documentation/checksums/notices, and verifies the archive against the staging files. It also checks every local crate against Cargo metadata and hashes all src files (including embedded scripts and icon data), manifests, lockfiles and packaging inputs before and after compilation to reject mixed revisions. Run with -CheckNotices to verify dependency metadata without starting a build. The resulting pc/dist-rust-* directory has an independent name; no startup configuration changes are made.

Startup acquires Migration before creating writers. Runtime::start binds the listener and prepares services; no queue worker or phone dispatcher starts until the Win32 message loop supplies its one-shot ready signal. On exit the local Admin must freeze the engine, private backend and Harness in order. If any is busy the previous freezes are rolled back. Only exit_ready closes the shell. The runtime drains services, records the closed profile checkpoint, then releases the singleton. Question hook endpoints use local-app-data rather than the roaming profile folder.

    cargo test --locked --offline -j 1 --features desktop,qa

Includes a test-only desktop integration on loopback using a generated profile, an empty catalog reply and no external service process. It always leaves engine.start disabled. It checks the production dispatcher, inability of a phone to invoke local administration, capability/approval fields, an unauthorized DSH read, disconnect cleanup and both outcomes of the local exit gate. A blocked serial-request test verifies that only an authenticated live codex_question_seen receipt can take the fast path; it still passes the engine's online and shutdown checks. Answers, edits and other mutations remain ordered. This does not bypass durable gateway acknowledgements or let a disconnected peer send a receipt.

## Local read-only commands

The former --self-test and --check-migration commands are parsed before a service can start. Either may accept exactly one optional --report=<absolute-local-new-file.json>. No-overwrite output is separate from the checked profile. Exit status: 0 ready / 2 valid but blocked / 3 invalid profile, package or smoke check / 5 invalid options or destination. Reports retain legacy JSON keys. coreAbi=0 means the dynamic core is absent, coreLinked=true identifies the static core. checks and notRun give the exact scope, not an assertion about a live desktop or phone. Self-test includes a memory-only WebSocket pair, E2EE, DPAPI, fixed package files, QR encoding and capability checks. Regular startup also checks the complete folder against SHA256SUMS.txt; this is consistency checking, not a digital signature. --compat does not start anything: the Python fallback is intentionally absent.

## Integration fixtures

Build the host **library** with feature qa only from local QA code. There is no test-mode switch in the release executable. All operations in Lab are confined to synthetic test directories and loopback. Do not use an existing PC, Bridge profile, files, or Codex directory for tests.

    Lab::start(root:&Path, codex_home:&Path).await -> Result<Lab,String>;
    Lab::start_offline_queue(root:&Path, codex_home:&Path).await -> Result<Lab,String>;
    lab.snapshot() -> serde_json::Value; // ephemeral phone pairing; never log it!
    lab.shutdown().await;

Pass two separate direct children of the same new temporary directory under TEMP. root must be empty, codex_home may contain only synthetic fixtures. No redirects/reparse points. Lab shares the authenticated dispatcher and response lanes with production; it never starts a model process, background service, RPC, hooks, Shell or public network listener. Read-only Lab disables mutation; offline_queue may mutate only the fixture's durable queue and upload staging storage. Delete the entire isolated fixture after lab.shutdown().await has returned.
