use windows::{
    core::w,
    Win32::UI::WindowsAndMessaging::{MessageBoxW, MB_ICONINFORMATION, MB_OK},
};
pub fn show() -> crate::Result<()> {
    unsafe {
        MessageBoxW(None,w!("流式合并自检通过。\n\n这是独立测试版，不会连接手机或接管正式任务。\n请通过测试脚本验证历史分页、只读同步和媒体预览。"),w!("Starly Bridge  ·  Rust 离线自检"),MB_OK|MB_ICONINFORMATION);
    }
    Ok(())
}
