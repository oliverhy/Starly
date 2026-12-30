//! String operations shared with ArkTS. Do not trim stored message bodies.
pub fn units(text: &str) -> usize {
    text.encode_utf16().count()
}

// ECMAScript trim() and /\s/ include U+FEFF, but exclude U+0085.
pub(crate) fn js_space(c: char) -> bool {
    c == '\u{feff}' || (c != '\u{0085}' && c.is_whitespace())
}
