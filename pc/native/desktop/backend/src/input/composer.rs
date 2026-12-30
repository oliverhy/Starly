//! Native Windows UI Automation for the *explicit* desktop mode. No mouse
//! coordinates, PowerShell, focus stealing, or clearing the user's draft.
use super::*;
use windows::{
    core::{w, PCWSTR},
    Win32::{
        Foundation::{HWND as Window, RECT},
        System::Com::{
            CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER,
            COINIT_MULTITHREADED,
        },
        UI::{Accessibility::*, Shell::ShellExecuteW, WindowsAndMessaging::SW_SHOWNORMAL},
    },
};
const DRAFT: &str = "电脑输入框已有草稿或附件；未覆盖，请先在电脑核对";
const EDITOR: &str = "未找到唯一、可核实且空白的 Codex 输入框；未自动点击";
const SETTING: &str = "无法核实 Codex 桌面设置，未输入指令，请在电脑核对";
const STAGED: &str = "输入框内容或焦点已变化，可能已留在电脑草稿中，未自动重试";
const THREAD: &str = "无法核对 Codex 任务标题，未发送";
struct Apartment;
impl Drop for Apartment {
    fn drop(&mut self) {
        unsafe { CoUninitialize() }
    }
}
struct Row {
    name: String,
    kind: UIA_CONTROLTYPE_ID,
    class: String,
    rect: RECT,
    enabled: bool,
    el: IUIAutomationElement,
}
struct Snapshot {
    rows: Vec<Row>,
    edit: usize,
}
impl Snapshot {
    fn editor(&self) -> &Row {
        &self.rows[self.edit]
    }
    fn attachments(&self) -> usize {
        self.rows
            .iter()
            .filter(|r| {
                r.kind == UIA_ButtonControlTypeId
                    && r.rect.bottom >= self.editor().rect.top - 230
                    && {
                        let key = r.name.to_ascii_lowercase();
                        [
                            "remove image",
                            "remove attachment",
                            "remove file",
                            "移除图片",
                            "移除图像",
                            "移除附件",
                            "移除文件",
                            "删除图片",
                            "删除附件",
                        ]
                        .iter()
                        .any(|v| key.starts_with(v))
                    }
            })
            .count()
    }
    fn bottom(&self) -> impl Iterator<Item = &Row> {
        let min = self.editor().rect.top - 12;
        self.rows
            .iter()
            .filter(move |r| r.enabled && r.kind == UIA_ButtonControlTypeId && r.rect.top >= min)
    }
    fn menu(&self) -> impl Iterator<Item = &Row> {
        self.rows.iter().filter(|r| {
            r.enabled
                && [
                    UIA_MenuItemControlTypeId,
                    UIA_ListItemControlTypeId,
                    UIA_RadioButtonControlTypeId,
                ]
                .contains(&r.kind)
        })
    }
}
fn is_editor(name: &str) -> bool {
    name.split_ascii_whitespace().any(|c| c == "ProseMirror")
}
fn clean(s: &str) -> String {
    s.replace("\r\n", "\n")
        .trim_matches(['\r', '\n', '\u{200b}', '\u{feff}'])
        .to_owned()
}
fn single<'a>(mut rows: impl Iterator<Item = &'a Row>) -> R<&'a Row> {
    let first = rows.next().ok_or(SETTING)?;
    if rows.next().is_some() {
        Err(SETTING)
    } else {
        Ok(first)
    }
}
struct Ui<'a> {
    guard: &'a Backend,
    thread: &'a str,
    title: &'a str,
    end: Instant,
    target: Target,
    a: IUIAutomation,
}
impl Ui<'_> {
    fn check(&self) -> R<()> {
        if self.guard.closed()
            || self.end <= Instant::now()
            || self.guard.0.state.lock().unwrap().busy(self.thread)
        {
            return Err(STALE);
        }
        self.target.check()
    }
    fn snapshot(&self) -> R<Snapshot> {
        self.check()?;
        unsafe {
            let root = self
                .a
                .ElementFromHandle(Window(self.target.hwnd))
                .map_err(|_| EDITOR)?;
            let screen = root.CurrentBoundingRectangle().map_err(|_| EDITOR)?;
            let height = screen.bottom - screen.top;
            if height < 240 || screen.right - screen.left < 350 {
                return Err(EDITOR);
            }
            let cache = self.a.CreateCacheRequest().map_err(|_| EDITOR)?;
            for prop in [
                UIA_NamePropertyId,
                UIA_ClassNamePropertyId,
                UIA_IsOffscreenPropertyId,
                UIA_IsEnabledPropertyId,
                UIA_ProcessIdPropertyId,
                UIA_BoundingRectanglePropertyId,
                UIA_ControlTypePropertyId,
            ] {
                cache.AddProperty(prop).map_err(|_| EDITOR)?
            }
            let cond = self.a.CreateTrueCondition().map_err(|_| EDITOR)?;
            let items = root
                .FindAllBuildCache(TreeScope_Descendants, &cond, &cache)
                .map_err(|_| EDITOR)?;
            let n = items.Length().map_err(|_| EDITOR)?;
            if !(1..=25_000).contains(&n) {
                return Err(EDITOR);
            }
            let mut rows = Vec::new();
            let mut edit = None;
            let current = self.target.title();
            let mut titled = current == self.title
                || current.strip_suffix(" - Codex") == Some(self.title)
                || current.strip_suffix(" — Codex") == Some(self.title);
            for i in 0..n {
                let Ok(el) = items.GetElement(i) else {
                    continue;
                };
                if el.CachedProcessId().ok() != Some(self.target.pid as i32)
                    || el.CachedIsOffscreen().is_ok_and(|v| v.as_bool())
                {
                    continue;
                }
                let Ok(rect) = el.CachedBoundingRectangle() else {
                    continue;
                };
                if rect.right <= rect.left
                    || rect.bottom <= rect.top
                    || rect.top < screen.top
                    || rect.bottom > screen.bottom
                    || rect.left < screen.left
                    || rect.right > screen.right
                {
                    continue;
                }
                let Ok(kind) = el.CachedControlType() else {
                    continue;
                };
                let name = el.CachedName().map(|x| x.to_string()).unwrap_or_default();
                // A sidebar title alone isn't proof of the active document.
                if name.trim() == self.title
                    && rect.top < screen.top + 135
                    && rect.left > screen.left + (screen.right - screen.left) / 6
                {
                    titled = true;
                }
                let enabled = el.CachedIsEnabled().is_ok_and(|x| x.as_bool());
                let class = el
                    .CachedClassName()
                    .map(|x| x.to_string())
                    .unwrap_or_default();
                if is_editor(&class)
                    && enabled
                    && rect.right - rect.left >= 160
                    && rect.bottom - rect.top >= 24
                    && rect.bottom >= screen.top + height * 55 / 100
                {
                    if edit.is_some() {
                        return Err(EDITOR);
                    }
                    edit = Some(rows.len());
                }
                rows.push(Row {
                    name,
                    kind,
                    class,
                    rect,
                    enabled,
                    el,
                });
            }
            if !titled {
                return Err(THREAD);
            }
            let out = Snapshot {
                rows,
                edit: edit.ok_or(EDITOR)?,
            };
            if out.bottom().any(|r| {
                matches!(
                    r.name.trim(),
                    "Stop" | "停止" | "Stop generating" | "停止生成" | "停止回答"
                )
            }) {
                return Err(STALE);
            }
            self.check()?;
            Ok(out)
        }
    }
    fn text(&self, el: &IUIAutomationElement) -> R<String> {
        unsafe {
            if el.CurrentIsPassword().map_err(|_| EDITOR)?.as_bool() {
                return Err(EDITOR);
            }
            if let Ok(value) =
                el.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            {
                if value.CurrentIsReadOnly().is_ok_and(|v| v.as_bool()) {
                    return Err(EDITOR);
                }
                return value
                    .CurrentValue()
                    .map(|v| clean(&v.to_string()))
                    .map_err(|_| EDITOR);
            }
            let pattern = el
                .GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                .map_err(|_| EDITOR)?;
            pattern
                .DocumentRange()
                .and_then(|p| p.GetText(16_004))
                .map(|t| clean(&t.to_string()))
                .map_err(|_| EDITOR)
        }
    }
    fn verify(&self, snapshot: &Snapshot, expected: &str, images: usize, focus: bool) -> R<()> {
        let editor = snapshot.editor();
        if !is_editor(&editor.class)
            || self.text(&editor.el)? != clean(expected)
            || snapshot.attachments() != images
        {
            return Err(DRAFT);
        }
        self.check()?;
        unsafe {
            if focus {
                editor.el.SetFocus().map_err(|_| EDITOR)?;
                sleep(Duration::from_millis(80));
            }
            let focused = self.a.GetFocusedElement().map_err(|_| FOCUS)?;
            if !self
                .a
                .CompareElements(&editor.el, &focused)
                .map_err(|_| FOCUS)?
                .as_bool()
                || !focused
                    .CurrentHasKeyboardFocus()
                    .map_err(|_| FOCUS)?
                    .as_bool()
                || self.text(&focused)? != clean(expected)
            {
                return Err(FOCUS);
            }
        }
        self.check()
    }
    fn click(&self, element: &Row) -> R<()> {
        self.check()?;
        unsafe {
            if element.el.CurrentName().map_err(|_| SETTING)?.to_string() != element.name
                || !element
                    .el
                    .CurrentIsEnabled()
                    .map_err(|_| SETTING)?
                    .as_bool()
                || element
                    .el
                    .CurrentIsOffscreen()
                    .map_err(|_| SETTING)?
                    .as_bool()
            {
                return Err(SETTING);
            }
            self.check()?;
            if let Ok(p) = element
                .el
                .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
            {
                p.Invoke().map_err(|_| SETTING)?
            } else {
                element
                    .el
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(
                        UIA_SelectionItemPatternId,
                    )
                    .and_then(|p| p.Select())
                    .map_err(|_| SETTING)?
            }
        }
        sleep(Duration::from_millis(230));
        self.check()
    }
    fn choose(&self, key: &str, value: &str) -> R<()> {
        if value.is_empty() {
            return Ok(());
        }
        let valid = labels::labels(key, value);
        if valid.is_empty() {
            return Err(SETTING);
        }
        let current = self.snapshot()?;
        self.verify(&current, "", 0, true)?;
        let primary = single(
            current
                .bottom()
                .filter(|row| labels::trigger(key, &row.name)),
        );
        let trigger = if key == "permissionMode" {
            primary?
        } else {
            primary.or_else(|_| {
                single(
                    current
                        .bottom()
                        .filter(|row| labels::model_button(&row.name)),
                )
            })?
        };
        if labels::selected(key, &trigger.name, &valid) {
            return Ok(());
        }
        self.click(trigger)?;
        for _ in 0..3 {
            let menu = self.snapshot()?;
            let selected = single(
                menu.menu()
                    .filter(|row| valid.contains(&labels::normalized(&row.name))),
            );
            if let Ok(chosen) = selected {
                self.click(chosen)?;
                let now = self.snapshot()?;
                if now
                    .bottom()
                    .any(|row| labels::selected(key, &row.name, &valid))
                {
                    return Ok(());
                }
                // Some desktop versions do not expose the current speed or
                // effort on the button. Reopen and verify a selected radio.
                let trigger = single(now.bottom().filter(|r| {
                    labels::trigger(key, &r.name)
                        || key != "permissionMode" && labels::model_button(&r.name)
                }))?;
                self.click(trigger)?;
                let menu = self.snapshot()?;
                let selected = single(
                    menu.menu()
                        .filter(|row| valid.contains(&labels::normalized(&row.name))),
                )?;
                let checked = unsafe {
                    selected
                        .el
                        .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(
                            UIA_SelectionItemPatternId,
                        )
                        .and_then(|p| p.CurrentIsSelected())
                        .is_ok_and(|v| v.as_bool())
                };
                if checked {
                    self.click(selected)?;
                    return Ok(());
                }
                return Err(SETTING);
            }
            self.click(single(
                menu.menu().filter(|r| labels::trigger(key, &r.name)),
            )?)?;
        }
        Err(SETTING)
    }
    fn stage(&self, item: &V, changed: &mut bool) -> R<()> {
        for key in ["model", "effort", "serviceTier", "permissionMode"] {
            self.choose(key, field(item, key))?
        }
        let mut images = 0;
        for url in item["images"].as_array().into_iter().flatten() {
            self.verify(&self.snapshot()?, "", images, true)?;
            *changed = true;
            clipboard::paste(self.target, url.as_str().ok_or(INVALID)?)?;
            images += 1;
            let mut accepted = false;
            for _ in 0..8 {
                let current = self.snapshot()?;
                if current.attachments() == images {
                    self.verify(&current, "", images, true)?;
                    accepted = true;
                    break;
                }
                sleep(Duration::from_millis(180));
            }
            if !accepted {
                return Err(STAGED);
            }
        }
        let text = field(item, "text");
        self.verify(&self.snapshot()?, "", images, true)?;
        *changed = true;
        self.target.type_text(text)?;
        self.verify(&self.snapshot()?, text, images, false)?;
        self.target.submit(field(item, "submitMode"))
    }
}
pub(super) fn send(
    item: &V,
    title: &str,
    app: &Backend,
) -> std::result::Result<(), (bool, &'static str)> {
    let t = field(item, "threadId");
    let title = title.trim();
    if title.is_empty() || !uuid(t) {
        return Err((false, THREAD));
    }
    if app.closed() || locked() {
        return Err((false, STALE));
    }
    let _com = unsafe {
        CoInitializeEx(None, COINIT_MULTITHREADED)
            .ok()
            .map_err(|_| (false, EDITOR))?;
        Apartment
    };
    let address: Vec<u16> = format!("codex://threads/{t}\0").encode_utf16().collect();
    unsafe {
        let result = ShellExecuteW(
            None,
            w!("open"),
            PCWSTR(address.as_ptr()),
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOWNORMAL,
        );
        if result.0 as usize <= 32 {
            return Err((false, THREAD));
        }
    }
    let start = Instant::now();
    let mut reason = EDITOR;
    while start.elapsed() < Duration::from_secs(6) {
        sleep(Duration::from_millis(310));
        if app.closed() {
            return Err((false, STALE));
        }
        let Ok(target) = Target::current() else {
            continue;
        };
        if !target.codex() {
            continue;
        }
        let a = unsafe {
            CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)
                .map_err(|_| (false, EDITOR))?
        };
        let ui = Ui {
            guard: app,
            thread: t,
            title,
            end: start + Duration::from_secs(35),
            target,
            a,
        };
        let snapshot = match ui.snapshot() {
            Ok(v) => v,
            Err(e) => {
                reason = e;
                continue;
            }
        };
        ui.verify(&snapshot, "", 0, true).map_err(|e| (false, e))?;
        let mut changed = false;
        return ui.stage(item, &mut changed).map_err(|e| {
            if changed {
                (true, STAGED)
            } else {
                (false, e)
            }
        });
    }
    Err((false, reason))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn visible_whitespace_is_a_user_draft() {
        assert_eq!(clean("\u{200b}\r\n"), "");
        assert_ne!(clean(" "), "");
        assert_ne!(clean("保留内容\u{200b}"), "");
        assert!(is_editor("foo ProseMirror bar"));
        assert!(!is_editor("fakeProseMirror"));
    }
}
