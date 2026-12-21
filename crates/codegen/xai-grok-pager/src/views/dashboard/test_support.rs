//! Helpers shared by the dashboard render and chrome test modules.

use ratatui::buffer::Buffer;

use super::row::DashboardRow;
use super::state::{DashboardRowId, RowState};

/// Visible text in left-to-right order, including wide-cell glyphs. Rows keep
/// their historical trailing newlines (`…text\n` per row, last included).
pub(super) fn buf_to_text(buf: &Buffer) -> String {
    crate::test_text::rows(buf)
        .iter()
        .map(|row| format!("{row}\n"))
        .collect()
}

/// A top-level dashboard row with defaults, for chrome and render tests.
pub(super) fn header_test_row(id: u32, state: RowState, label: &str) -> DashboardRow {
    use crate::app::agent::AgentId;
    DashboardRow {
        id: DashboardRowId::TopLevel(AgentId(id as usize)),
        session_id: None,
        label: label.to_string(),
        subtitle: None,
        state,
        activity: None,
        secondary_line: None,
        cwd_display: String::new(),
        cwd: std::path::PathBuf::from("/tmp"),
        last_change_at: std::time::SystemTime::now(),
        pinned: false,
        badges: Vec::new(),
        context_pct: None,
    }
}
