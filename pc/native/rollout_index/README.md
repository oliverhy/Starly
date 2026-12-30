# Rust rollout index scanner (Windows)

The Windows Bridge can use a bundled Rust DLL on the **first index build** for a history file of at least 16 MiB. It builds the same detail/activity/settings byte offsets as the Python scanner. It does not parse the transcript, open Codex, alter the SQLite format, or change the phone protocol.

- Small files, existing index hits, appends, and rebuilds of old entries continue on the existing path.
- Python handles a trailing line without a newline and still owns JSON validation. A missing/incompatible DLL, an unsupported scan, or a file changing during the scan falls back to Python before publishing an index.
- The DLL is loaded from the package's `starly_native` directory (or the crate's standard Release build directory for source runs). No environment variable or phone data controls the DLL search path.

From the repository root, using an installed Windows MSVC Rust toolchain and the normal Python build environment:

```powershell
cargo build --manifest-path pc/native/rollout_index/Cargo.toml --release --locked
python pc/build_exe.py --webrtc --rust-rollout-index pc/native/rollout_index/target/release/starly_rollout_index.dll
```

Omit `--webrtc` for a build without that optional transport. The normal build automatically includes the DLL if it is present at the crate's standard Release path. With no DLL the Bridge behaves as a Python-only build. For an offline build with cached crates, pass `--offline` to Cargo.

To run the production parity/fallback tests and include the real library check:

```powershell
$env:STARLY_TEST_ROLLOUT_DLL = (Resolve-Path pc/native/rollout_index/target/release/starly_rollout_index.dll).Path
python -B -m unittest pc.test_rollout_native_index
```
