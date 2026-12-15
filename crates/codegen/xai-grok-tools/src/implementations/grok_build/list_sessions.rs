//! Read-only discovery of the other resident root sessions hosted by the same
//! agent process. The `agent_id` each row carries is the address
//! `send_subagent_message` accepts to steer, queue, or interject into that
//! session mid-turn.

use crate::implementations::grok_build::task::types::{
    PeerSessionSnapshot, SessionIdResource, SubagentEvent, SubagentEventSender,
};
use crate::types::tool::{ToolKind, ToolNamespace};

pub const LIST_SESSIONS_TOOL_NAME: &str = "list_sessions";

/// How long to wait for the coordinator's roster reply before failing closed.
const LIST_SESSIONS_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(5);

/// No parameters: the roster query covers every resident peer session.
#[derive(Debug, Clone, Default, serde::Serialize, serde::Deserialize, schemars::JsonSchema)]
pub struct ListSessionsInput {}

#[derive(
    Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize, schemars::JsonSchema,
)]
pub struct ListSessionsOutput {
    pub sessions: Vec<PeerSessionSnapshot>,
}

impl std::fmt::Display for ListSessionsOutput {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        if self.sessions.is_empty() {
            return f.write_str("No other resident sessions.");
        }
        writeln!(f, "{} resident session(s):", self.sessions.len())?;
        for session in &self.sessions {
            let title = session
                .title
                .as_deref()
                .unwrap_or_else(|| session.cwd.as_str());
            write!(
                f,
                "\n- [{}] {} ({}) — {title} — {}",
                if session.is_self { "self" } else { "peer" },
                session.agent_id,
                session.session_id,
                session.activity,
            )?;
        }
        Ok(())
    }
}

impl xai_tool_runtime::ToolOutput for ListSessionsOutput {}

#[derive(Debug, Default)]
pub struct ListSessionsTool;

impl crate::types::tool_metadata::ToolMetadata for ListSessionsTool {
    fn kind(&self) -> ToolKind {
        ToolKind::List
    }

    fn tool_namespace(&self) -> ToolNamespace {
        ToolNamespace::GrokBuild
    }

    fn description_template(&self) -> &str {
        "List the resident root sessions hosted by this agent process. \
         Each row carries the durable agent ID that send_subagent_message accepts \
         as its subagent_id to deliver a message to that session mid-turn \
         (steer joins the running turn at its next safe point; queue waits for a later turn; \
         interject interrupts a session that is waiting on background work). \
         The row marked [self] is this session; it cannot message itself. \
         Read-only: this tool never modifies another session."
    }
}

impl xai_tool_runtime::Tool for ListSessionsTool {
    type Args = ListSessionsInput;
    type Output = ListSessionsOutput;

    fn id(&self) -> xai_tool_protocol::ToolId {
        xai_tool_protocol::ToolId::new(LIST_SESSIONS_TOOL_NAME).expect("valid tool id")
    }

    fn description(
        &self,
        _ctx: &xai_tool_runtime::ListToolsContext,
    ) -> xai_tool_types::ToolDescription {
        xai_tool_types::ToolDescription::new(
            LIST_SESSIONS_TOOL_NAME,
            crate::types::tool_metadata::ToolMetadata::sanitized_description_template(self),
        )
    }

    fn capabilities(&self) -> xai_tool_protocol::ToolCapabilities {
        xai_tool_protocol::ToolCapabilities {
            is_read_only: true,
            tool_scope: Some(xai_tool_protocol::ToolScope::Read),
            ..Default::default()
        }
    }

    #[tracing::instrument(name = "tool.list_sessions", skip_all)]
    async fn run(
        &self,
        ctx: xai_tool_runtime::ToolCallContext,
        _input: ListSessionsInput,
    ) -> Result<ListSessionsOutput, xai_tool_runtime::ToolError> {
        let resources = crate::types::tool_metadata::shared_resources(&ctx)?;
        let (event_tx, session_id) = {
            let res = resources.lock().await;
            (
                res.get::<SubagentEventSender>().cloned(),
                res.get::<SessionIdResource>().map(|id| id.0.clone()),
            )
        };
        let (Some(event_tx), Some(session_id)) = (event_tx, session_id) else {
            return Ok(ListSessionsOutput {
                sessions: Vec::new(),
            });
        };
        let (respond_to, response_rx) = tokio::sync::oneshot::channel();
        event_tx
            .send(SubagentEvent::ListPeerSessions(
                crate::implementations::grok_build::task::types::SubagentListPeerSessionsRequest {
                    request_session_id: session_id,
                    respond_to,
                },
            ))
            .map_err(|_| {
                xai_tool_runtime::ToolError::custom(
                    "channel_closed",
                    "Subagent coordinator channel closed — cannot list sessions",
                )
            })?;
        let sessions = match tokio::time::timeout(LIST_SESSIONS_TIMEOUT, response_rx).await {
            Ok(Ok(sessions)) => sessions,
            Ok(Err(_)) | Err(_) => {
                return Err(xai_tool_runtime::ToolError::custom(
                    "channel_closed",
                    "Session roster reply channel closed before the snapshot arrived",
                ));
            }
        };
        Ok(ListSessionsOutput { sessions })
    }
}

#[cfg(test)]
#[path = "list_sessions_tests.rs"]
mod tests;
