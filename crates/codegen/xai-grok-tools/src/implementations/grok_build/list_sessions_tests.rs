use super::*;
use crate::implementations::grok_build::task::coordinator::{
    ActiveMessageAdmission, ChildCompletion, ChildControl, ChildRunOutput, ChildRunRequest,
    ChildRunner, SendBoxFuture, SubagentCoordinator, SubagentProgress,
};
use crate::implementations::grok_build::task::types::{
    ActiveAgentMessageDelivery, PeerSessionSnapshot, SubagentDescribeOutcome,
    SubagentValidateTypeOutcome,
};
use crate::types::resources::{Resources, SharedResources};
use crate::types::tool_metadata::test_ctx;

const TEST_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(5);

async fn completes<T>(future: impl std::future::Future<Output = T>) -> T {
    tokio::time::timeout(TEST_TIMEOUT, future)
        .await
        .expect("list_sessions test operation timed out")
}

struct RosterStubControl;

impl ChildControl for RosterStubControl {
    type ProgressFuture = std::future::Ready<SubagentProgress>;

    fn progress(&self) -> Self::ProgressFuture {
        std::future::ready(SubagentProgress::default())
    }

    fn send_active_message(
        &self,
        _delivery: ActiveAgentMessageDelivery,
    ) -> SendBoxFuture<ActiveMessageAdmission> {
        Box::pin(std::future::pending())
    }

    fn cancel(&self) {}
}

struct RosterStubRunner {
    sessions: Vec<PeerSessionSnapshot>,
}

impl ChildRunner for RosterStubRunner {
    type Control = RosterStubControl;
    type RootControl = crate::implementations::grok_build::task::root_control::NoRootControl;
    type CompletionData = ();
    type RunFuture = SendBoxFuture<ChildRunOutput<()>>;
    type ValidateFuture = SendBoxFuture<SubagentValidateTypeOutcome>;
    type DescribeFuture = SendBoxFuture<SubagentDescribeOutcome>;

    fn run(&self, _request: ChildRunRequest<Self::Control>) -> Self::RunFuture {
        Box::pin(std::future::pending())
    }

    fn validate_type(&self, _: String, _: String) -> Self::ValidateFuture {
        Box::pin(std::future::pending())
    }

    fn describe_type(&self, _: String, _: Option<String>, _: String) -> Self::DescribeFuture {
        Box::pin(std::future::pending())
    }

    fn on_completed(
        &self,
        _: ChildCompletion<Self::CompletionData>,
        terminal_published: Box<dyn FnOnce() + Send>,
    ) {
        terminal_published();
    }

    fn supports_wake(&self) -> bool {
        false
    }

    fn resident_peer_sessions(&self) -> Vec<PeerSessionSnapshot> {
        self.sessions.clone()
    }
}

fn snapshot(agent_id: &str, session_id: &str) -> PeerSessionSnapshot {
    PeerSessionSnapshot {
        agent_id: agent_id.to_owned(),
        session_id: session_id.to_owned(),
        title: Some(format!("{agent_id} title")),
        cwd: std::env::temp_dir()
            .join(agent_id)
            .to_string_lossy()
            .into_owned(),
        activity: "idle".to_owned(),
        is_self: false,
    }
}

async fn run_tool(resources: SharedResources) -> ListSessionsOutput {
    completes(xai_tool_runtime::Tool::run(
        &ListSessionsTool,
        test_ctx(resources),
        ListSessionsInput::default(),
    ))
    .await
    .expect("tool run must not error")
}

#[tokio::test]
async fn coordinator_marks_the_requesting_session_as_self() {
    let (sender, receiver) = SubagentCoordinator::<RosterStubRunner>::channel();
    let runner = RosterStubRunner {
        sessions: vec![
            snapshot("ag1.peer-a", "sess-a"),
            snapshot("ag1.self", "sess-self"),
        ],
    };
    let mut resources = Resources::new();
    resources.insert(sender.event_sender());
    resources.insert(SessionIdResource("sess-self".to_owned()));
    let shared = resources.into_shared();

    let local = tokio::task::LocalSet::new();
    let output = local
        .run_until(async move {
            tokio::task::spawn_local(async move {
                SubagentCoordinator::from_channel(receiver, runner, Default::default())
                    .run()
                    .await;
            });
            run_tool(shared).await
        })
        .await;
    assert_eq!(2, output.sessions.len());
    let peer = output
        .sessions
        .iter()
        .find(|s| s.session_id == "sess-a")
        .expect("peer row present");
    assert!(!peer.is_self);
    assert_eq!("ag1.peer-a", peer.agent_id);
    let own = output
        .sessions
        .iter()
        .find(|s| s.session_id == "sess-self")
        .expect("self row present");
    assert!(own.is_self);
}

#[tokio::test]
async fn missing_resources_report_an_empty_roster() {
    let output = run_tool(Resources::new().into_shared()).await;
    assert!(output.sessions.is_empty());
}

#[tokio::test]
async fn closed_coordinator_channel_fails_the_tool() {
    let (sender, receiver) = SubagentCoordinator::<RosterStubRunner>::channel();
    drop(receiver);
    let mut resources = Resources::new();
    resources.insert(sender.event_sender());
    resources.insert(SessionIdResource("sess-self".to_owned()));
    completes(xai_tool_runtime::Tool::run(
        &ListSessionsTool,
        test_ctx(resources.into_shared()),
        ListSessionsInput::default(),
    ))
    .await
    .expect_err("closed channel must fail the tool run");
}

#[test]
fn output_renders_rows_with_self_and_peer_markers() {
    let output = ListSessionsOutput {
        sessions: vec![
            PeerSessionSnapshot {
                agent_id: "ag1.self".to_owned(),
                session_id: "sess-self".to_owned(),
                title: Some("self title".to_owned()),
                cwd: std::env::temp_dir()
                    .join("self")
                    .to_string_lossy()
                    .into_owned(),
                activity: "working".to_owned(),
                is_self: true,
            },
            PeerSessionSnapshot {
                agent_id: "ag1.peer".to_owned(),
                session_id: "sess-peer".to_owned(),
                title: None,
                cwd: std::env::temp_dir()
                    .join("peer")
                    .to_string_lossy()
                    .into_owned(),
                activity: "idle".to_owned(),
                is_self: false,
            },
        ],
    };
    let rendered = output.to_string();
    assert!(rendered.contains("[self]"), "{rendered}");
    assert!(rendered.contains("[peer]"), "{rendered}");
    assert!(rendered.contains("ag1.peer"), "{rendered}");
}

#[test]
fn empty_roster_renders_a_note() {
    let output = ListSessionsOutput {
        sessions: Vec::new(),
    };
    assert_eq!("No other resident sessions.", output.to_string());
}
