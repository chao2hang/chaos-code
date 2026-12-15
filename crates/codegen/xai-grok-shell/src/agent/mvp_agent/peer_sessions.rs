//! Peer root sessions: `list_sessions` roster snapshots and root-control
//! resolution for `send_subagent_message` peer routing.
//!
//! All lookups run on the MvpAgent's `LocalSet` thread (the coordinator's
//! `ShellChildRunner` calls in synchronously through `LocalRef`), so the
//! `Rc`/`RefCell` registry is safe to touch here.

use agent_client_protocol as acp;

use super::MvpAgent;
use xai_grok_tools::implementations::grok_build::task::types::PeerSessionSnapshot;

impl MvpAgent {
    /// Root control for a resident root addressed by durable agent id.
    /// `None` when no live (resident, local-origin) root owns that id.
    pub(crate) fn resolve_root_control_by_agent(
        &self,
        agent_id: &xai_message_delivery_core::AgentId,
    ) -> Option<crate::agent::subagent::ShellRootControl> {
        let snapshot = self
            .session_registry
            .agent_directory
            .borrow()
            .live_root_by_agent(agent_id)?;
        self.build_root_control(&snapshot)
    }

    /// Root control for a resident root addressed by session id. The sender
    /// lookup in `agent_targets` uses this to prove the sender is not the
    /// target's own session.
    pub(crate) fn resolve_root_control_by_session(
        &self,
        session_id: &str,
    ) -> Option<crate::agent::subagent::ShellRootControl> {
        let snapshot = self
            .session_registry
            .agent_directory
            .borrow()
            .live_root_by_session(&acp::SessionId::new(session_id.to_owned()))?;
        self.build_root_control(&snapshot)
    }

    fn build_root_control(
        &self,
        snapshot: &super::agent_directory::RootDirectorySnapshot,
    ) -> Option<crate::agent::subagent::ShellRootControl> {
        let handle = self.resident_handle(&snapshot.session_id)?;
        let (title, cwd) = {
            let session_id = snapshot.session_id.0.to_string();
            let (title, _) = self
                .resident_roster_titles
                .borrow()
                .get(&session_id)
                .cloned()
                .unwrap_or_default();
            let cwd = handle
                .display_cwd
                .clone()
                .unwrap_or_else(|| handle.info.cwd.clone());
            (title, cwd)
        };
        let label = title
            .as_deref()
            .filter(|title| !title.is_empty())
            .map(|title| format!("{title} ({cwd})"))
            .unwrap_or(cwd);
        Some(crate::agent::subagent::ShellRootControl::new(
            handle.cmd_tx.clone(),
            snapshot.agent_id.clone(),
            snapshot.session_id.0.to_string(),
            snapshot.attempt_id.clone(),
            snapshot.generation,
            label,
        ))
    }

    /// The `list_sessions` roster: every live local root with its dashboard
    /// display fields. Headless and non-resident sessions are excluded, so
    /// the tool's view matches the dashboard's.
    pub(crate) fn resident_peer_sessions(&self) -> Vec<PeerSessionSnapshot> {
        let snapshots = self.session_registry.agent_directory.borrow().live_roots();
        snapshots
            .iter()
            .filter_map(|snapshot| {
                let entry = self.resident_roster_entry(&snapshot.session_id)?;
                Some(PeerSessionSnapshot {
                    agent_id: snapshot.agent_id.to_string(),
                    session_id: entry.session_id,
                    title: entry.title,
                    cwd: entry.cwd,
                    activity: peer_activity(&entry.activity),
                    is_self: false,
                })
            })
            .collect()
    }
}

fn peer_activity(activity: &crate::agent::roster::RosterActivity) -> String {
    match activity {
        crate::agent::roster::RosterActivity::Working => "working",
        crate::agent::roster::RosterActivity::Idle => "idle",
        crate::agent::roster::RosterActivity::NeedsInput => "needs_input",
        crate::agent::roster::RosterActivity::Dormant => "dormant",
        crate::agent::roster::RosterActivity::Completed => "completed",
        crate::agent::roster::RosterActivity::Dead => "dead",
    }
    .to_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn peer_activity_names_every_roster_state() {
        use crate::agent::roster::RosterActivity;
        assert_eq!("working", peer_activity(&RosterActivity::Working));
        assert_eq!("idle", peer_activity(&RosterActivity::Idle));
        assert_eq!("needs_input", peer_activity(&RosterActivity::NeedsInput));
        assert_eq!("dormant", peer_activity(&RosterActivity::Dormant));
        assert_eq!("completed", peer_activity(&RosterActivity::Completed));
        assert_eq!("dead", peer_activity(&RosterActivity::Dead));
    }
}
