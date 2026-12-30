//! Desktop picker labels. All selectors are local; mobile values are compared
//! as normalized literals, never interpolated into an expression.
use super::*;
use regex::Regex;

fn version() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"(?i)(?:^|[^\w])(?:gpt-?)?\d+\.\d+(?:[^\w]|$)|\b(?:sol|astra|terra|luna)\b")
            .unwrap()
    })
}
pub(super) fn model_button(s: &str) -> bool {
    version().is_match(s)
}
pub(super) fn normalized(s: &str) -> String {
    let s = s.trim().to_ascii_lowercase();
    s.strip_prefix("gpt-")
        .or_else(|| s.strip_prefix("gpt "))
        .unwrap_or(&s)
        .replace(['-', '·', '_'], " ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}
pub(super) fn labels(key: &str, value: &str) -> Vec<String> {
    if value.is_empty() {
        return Vec::new();
    }
    let synonyms: &[&str] = match (key, value) {
        ("model", _) => return vec![normalized(value)],
        ("effort", "none") => &["None", "无"],
        ("effort", "minimal") => &["Minimal", "最低"],
        ("effort", "low") => &["Low", "低"],
        ("effort", "medium") => &["Medium", "中"],
        ("effort", "high") => &["High", "高"],
        ("effort", "xhigh") => &["Extra high", "XHigh", "极高"],
        ("effort", "max") => &["Max", "最高", "最大"],
        ("effort", "ultra") => &["Ultra", "超高"],
        ("permissionMode", "default") => &[
            "Default permissions",
            "Ask for approval",
            "Default",
            "默认权限",
            "请求批准",
            "请求审批",
        ],
        ("permissionMode", "autoApprove") => &[
            "Auto-review",
            "Auto review",
            "Approve for me",
            "自动审批",
            "自动审核",
            "代我审批",
        ],
        ("permissionMode", "readOnly") => &["Read only", "Read-only", "只读"],
        ("permissionMode", "fullAccess") => &["Full access", "完全访问权限", "完全访问"],
        ("serviceTier", "priority" | "fast") => &["Fast", "Priority", "快速"],
        ("serviceTier", "standard" | "default") => &["Standard", "标准"],
        ("serviceTier", "ultrafast") => &["Ultra Fast", "Ultrafast", "极速"],
        _ => &[],
    };
    synonyms.iter().map(|s| normalized(s)).collect()
}
pub(super) fn trigger(key: &str, name: &str) -> bool {
    let keys: &[&str] = match key {
        "model" => &[
            "Model",
            "Open model picker",
            "Switch model",
            "模型",
            "选择模型",
            "切换模型",
        ],
        "effort" => &[
            "Reasoning effort",
            "Reasoning",
            "Effort",
            "推理强度",
            "思考强度",
            "思考深度",
        ],
        "serviceTier" => &["Speed", "服务档位", "速度", "推理速度"],
        "permissionMode" => &[
            "Permissions",
            "Permission mode",
            "权限",
            "权限模式",
            "默认权限",
            "完全访问",
            "只读",
            "自动审核",
            "Auto-review",
            "Default permissions",
            "Full access",
            "Read only",
        ],
        _ => &[],
    };
    let key = normalized(name);
    keys.iter().any(|v| normalized(v) == key)
}
pub(super) fn selected(key: &str, name: &str, valid: &[String]) -> bool {
    let name = normalized(name);
    valid.iter().any(|wanted| {
        if &name == wanted {
            return true;
        }
        if key == "permissionMode" {
            return false;
        }
        let Some(at) = name.find(wanted) else {
            return false;
        };
        let (left, right) = (&name[..at], &name[at + wanted.len()..]);
        if !left.is_empty() && !left.ends_with(' ') || !right.is_empty() && !right.starts_with(' ')
        {
            return false;
        }
        if key=="model" {
            // "6.2 Sol" is a different model, not a selected "6.2".
            // Desktop buttons may append effort and speed, not arbitrary
            // variant names or dates. Unknown labels must fail closed.
            static SUFFIX: OnceLock<Regex>=OnceLock::new();
            return left.is_empty() && SUFFIX.get_or_init(|| Regex::new(
                r"^(?: (?:none|minimal|low|medium|high|extra high|xhigh|max|ultra|无|最低|低|中|高|极高|最高|最大|超高))?(?: (?:priority|fast|standard|ultra fast|ultrafast|快速|标准|极速))?$"
            ).unwrap()).is_match(right);
        }
        !((wanted == "high" && left.ends_with("extra "))
            || (wanted == "fast" && left.ends_with("ultra ")))
    })
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn literal_selector_does_not_confuse_other_models_tiers_or_permissions() {
        assert!(selected(
            "model",
            "6.2 Sol High",
            &labels("model", "gpt-6.2-sol")
        ));
        assert!(!selected("model", "6.21 Sol", &labels("model", "gpt-6.2")));
        assert!(!selected("model", "6.2 Sol", &labels("model", "gpt-6.2")));
        assert!(!selected(
            "model",
            "6.2-sol-20261130",
            &labels("model", "gpt-6.2-sol")
        ));
        assert!(selected(
            "model",
            "GPT 6.2 Sol · 极高 · 快速",
            &labels("model", "gpt-6.2-sol")
        ));
        assert!(!selected("effort", "Extra high", &labels("effort", "high")));
        assert!(!selected(
            "serviceTier",
            "Ultra Fast",
            &labels("serviceTier", "fast")
        ));
        assert!(!selected(
            "permissionMode",
            "Full access for this session",
            &labels("permissionMode", "fullAccess")
        ));
        assert!(!trigger("permissionMode", "允许一次"));
    }
}
