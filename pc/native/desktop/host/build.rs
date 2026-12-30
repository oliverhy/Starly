//! Native resources are compiled with the Windows SDK already used by MSVC.
//! No generator executable or image files are needed at run time.
use base64::{engine::general_purpose::STANDARD, Engine as _};
use std::{env, fs, path::PathBuf, process::Command};
fn compiler() -> Option<PathBuf> {
    let base = PathBuf::from(env::var_os("ProgramFiles(x86)")?).join("Windows Kits/10/bin");
    let mut installed = fs::read_dir(base)
        .ok()?
        .flatten()
        .filter_map(|entry| {
            let version: Vec<u32> = entry
                .file_name()
                .to_str()?
                .split('.')
                .map(str::parse)
                .collect::<Result<_, _>>()
                .ok()?;
            let file = entry.path().join("x64/rc.exe");
            if file.is_file() {
                Some((version, file))
            } else {
                None
            }
        })
        .collect::<Vec<_>>();
    installed.sort();
    Some(installed.pop()?.1)
}
fn main() {
    println!("cargo:rerun-if-changed=../../bridge_lab/src/tray-icon.b64");
    println!("cargo:rerun-if-changed=windows.manifest");
    println!("cargo:rerun-if-changed=build.rs");
    if env::var_os("CARGO_FEATURE_DESKTOP").is_none() {
        return;
    }
    let destination = PathBuf::from(env::var_os("OUT_DIR").expect("OUT_DIR"));
    let png = STANDARD
        .decode(include_str!("../../bridge_lab/src/tray-icon.b64").trim())
        .expect("tray icon");
    assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
    assert_eq!(png[19], 32);
    assert_eq!(png[23], 32);
    let mut icon = vec![0, 0, 1, 0, 1, 0, 32, 32, 0, 0, 1, 0, 32, 0];
    icon.extend_from_slice(&(png.len() as u32).to_le_bytes());
    icon.extend_from_slice(&22u32.to_le_bytes());
    icon.extend_from_slice(&png);
    fs::write(destination.join("starly.ico"), icon).expect("write icon");
    let version = env!("CARGO_PKG_VERSION");
    let base = version.split('-').next().unwrap();
    let iteration = env!("CARGO_PKG_VERSION_PRE")
        .strip_prefix("rc.")
        .unwrap_or("0")
        .parse::<u16>()
        .unwrap();
    let parts = base.replace('.', ",");
    fs::write(
        destination.join("starly.rc"),
        format!(
            r#"
1 ICON "starly.ico"
1 VERSIONINFO
FILEVERSION {parts},{iteration}
PRODUCTVERSION {parts},{iteration}
FILEOS 0x40004
FILETYPE 1
BEGIN
 BLOCK "StringFileInfo"
 BEGIN
  BLOCK "040904b0"
  BEGIN
   VALUE "FileDescription", "Starly PC Bridge (Rust release candidate)\0"
   VALUE "FileVersion", "{base}.{iteration}\0"
   VALUE "InternalName", "StarlyBridge\0"
   VALUE "OriginalFilename", "StarlyBridge.exe\0"
   VALUE "ProductName", "Starly\0"
   VALUE "ProductVersion", "{version}\0"
  END
 END
 BLOCK "VarFileInfo"
 BEGIN
  VALUE "Translation", 0x409, 1200
 END
END
"#
        ),
    )
    .expect("write resources");
    let success = Command::new(compiler().expect("Windows SDK rc.exe is required"))
        .current_dir(&destination)
        .args(["/nologo", "/fo", "starly.res", "starly.rc"])
        .status()
        .expect("Windows resource compiler");
    assert!(success.success(), "failed to compile Windows resources");
    let rc = destination.join("starly.res");
    let xml = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("windows.manifest");
    println!("cargo:rustc-link-arg-bin=StarlyBridge={}", rc.display());
    println!("cargo:rustc-link-arg-bin=StarlyBridge=/MANIFEST:EMBED");
    println!(
        "cargo:rustc-link-arg-bin=StarlyBridge=/MANIFESTINPUT:{}",
        xml.display()
    );
}
