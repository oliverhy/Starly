#![windows_subsystem = "windows"]
//! The application binary deliberately has no lab, use-profile or network
//! override flags. Local takeover is the same for manual and autostart paths.
fn main() -> std::process::ExitCode {
    starly_host::entry().into()
}
