//! CJK-aware buffer readers for tests. Compiled only under `test` or
//! `test-support` builds (the same gate the other cross-crate test helpers
//! use), so sibling crates' test builds can share one implementation instead
//! of re-deriving the wide-glyph walk at every call site.
//!
//! Why this exists: a CJK glyph occupies two terminal columns and ratatui
//! stores the trailing one as an empty filler cell. Naive per-cell iteration
//! therefore reads `已复制` back as `已 复 制`, breaking substring assertions
//! and click-column math. These readers walk glyph-leading columns only.

use ratatui::buffer::Buffer;
use ratatui::layout::Rect;
use unicode_width::UnicodeWidthStr;

/// Read the rows of `area` (clamped to the buffer) into one `String` per row,
/// skipping every wide glyph's filler column.
pub fn rows_in(buf: &Buffer, area: Rect) -> Vec<String> {
    let full = *buf.area();
    let area = area.intersection(full);
    (area.top()..area.bottom())
        .map(|y| {
            let mut row = String::new();
            let mut x = area.left();
            while x < area.right() {
                if let Some(cell) = buf.cell((x, y)) {
                    let s = cell.symbol();
                    row.push_str(s);
                    x += (s.width() as u16).max(1);
                } else {
                    x += 1;
                }
            }
            row
        })
        .collect()
}

/// [`rows_in`] over the buffer's whole area.
pub fn rows(buf: &Buffer) -> Vec<String> {
    rows_in(buf, *buf.area())
}

/// [`rows`] joined with `\n` (no trailing newline) — the shape the modal and
/// render tests' `contains` assertions expect.
pub fn text(buf: &Buffer) -> String {
    rows(buf).join("\n")
}

/// [`rows_in`] joined with `\n` (no trailing newline).
pub fn text_in(buf: &Buffer, area: Rect) -> String {
    rows_in(buf, area).join("\n")
}

/// Display-width column where `needle` starts in `text`, i.e. the terminal
/// column a click on `needle`'s first glyph lands on. Byte offsets and
/// columns diverge once `text` carries CJK, so drag-hit and hover math must
/// use this instead of `str::find` cast to a column.
pub fn display_col(text: &str, needle: &str) -> Option<u16> {
    let at = text.find(needle)?;
    Some(text[..at].width() as u16)
}
