use super::*;
use crate::agent::subagent::ShellRootControl;
use tokio_util::sync::CancellationToken;
use xai_grok_tools::implementations::grok_build::task::backend::{ChannelBackend, SubagentBackend};
use xai_grok_tools::implementations::grok_build::task::coordinator::{
    ActiveMessageAdmission, ChildCompletion, ChildControl, ChildRunOutput, ChildRunRequest,
    ChildRunner, CoordinatorConfig, LocalBoxFuture, SendBoxFuture, StartedChild,
    SubagentCoordinator, SubagentProgress,
};
use xai_grok_tools::implementations::grok_build::task::types::{
    ActiveAgentMessageDelivery, ActiveAgentMessageOperation, ActiveAgentMessageOutcome,
    ActiveAgentMessageRequest, SubagentDescribeOutcome, SubagentOwner, SubagentRequest,
    SubagentValidateTypeOutcome,
};

const TEST_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(15);

async fn await_with_timeout<T>(future: impl Future<Output = T>) -> T {
    tokio::time::timeout(TEST_TIMEOUT, future)
        .await
        .expect("child-runtime test wait timed out")
}

struct SnapshotProbeControl {
    runtime: ShellChildRuntime,
    live_prompt_index: std::sync::Arc<std::sync::atomic::AtomicUsize>,
}

impl ChildControl for SnapshotProbeControl {
    type ProgressFuture = LocalBoxFuture<SubagentProgress>;

    fn progress(&self) -> Self::ProgressFuture {
        self.runtime.progress()
    }

    fn send_active_message(
        &self,
        delivery: ActiveAgentMessageDelivery,
    ) -> SendBoxFuture<ActiveMessageAdmission> {
        let admission = self.runtime.send_active_message(delivery);
        self.live_prompt_index
            .store(8, std::sync::atomic::Ordering::Release);
        admission
    }

    fn cancel(&self) {
        self.runtime.cancel();
    }
}

struct SnapshotProbeRunner {
    child_cmd_tx: mpsc::UnboundedSender<SessionCommand>,
    receipt_sink: mpsc::Sender<PromptTurnReceipt>,
    handle_target_session_id: String,
    force_queue_envelope: bool,
    active_message_parent_session_id: String,
    live_prompt_index: std::sync::Arc<std::sync::atomic::AtomicUsize>,
    started: mpsc::UnboundedSender<()>,
}

impl ChildRunner for SnapshotProbeRunner {
    type Control = SnapshotProbeControl;
    type RootControl =
        xai_grok_tools::implementations::grok_build::task::root_control::NoRootControl;
    type CompletionData = ();
    type RunFuture = LocalBoxFuture<ChildRunOutput<()>>;
    type ValidateFuture = LocalBoxFuture<SubagentValidateTypeOutcome>;
    type DescribeFuture = LocalBoxFuture<SubagentDescribeOutcome>;

    fn run(&self, run: ChildRunRequest<Self::Control>) -> Self::RunFuture {
        let child_cmd_tx = self.child_cmd_tx.clone();
        let receipt_sink = self.receipt_sink.clone();
        let handle_target_session_id = self.handle_target_session_id.clone();
        let force_queue_envelope = self.force_queue_envelope;
        let active_message_parent_session_id = self.active_message_parent_session_id.clone();
        let live_prompt_index = std::sync::Arc::clone(&self.live_prompt_index);
        let started = self.started.clone();
        Box::pin(async move {
            let was_started = run
                .reporter
                .started(StartedChild {
                    child_session_id: run.request.id.clone(),
                    persona: None,
                    resumed_from: None,
                    child_cwd: String::new(),
                    worktree_path: None,
                    effective_model_id: "test-model".to_owned(),
                    definition_background: false,
                    control: SnapshotProbeControl {
                        runtime: ShellChildRuntime {
                            message_delivery:
                                crate::session::message_delivery::MessageDeliveryHandle::new(
                                    child_cmd_tx.clone(),
                                    handle_target_session_id,
                                ),
                            child_cmd_tx,
                            active_message_target_session_id: run.request.id.clone(),
                            active_message_target_agent_id:
                                xai_message_delivery_core::AgentId::parse("ag1.c1")
                                    .expect("test child id"),
                            active_message_target_generation: run.generation,
                            child_signals: crate::session::signals::SessionSignalsHandle::new(),
                            _child_thread: Some(SessionThread::from_handle(std::thread::spawn(
                                || {},
                            ))),
                            receipt_sink,
                            force_queue_envelope,
                            active_message_parent_session_id,
                            active_message_parent_prompt_index: std::sync::Arc::clone(
                                &live_prompt_index,
                            ),
                        },
                        live_prompt_index,
                    },
                })
                .await;
            assert!(was_started, "probe child must become active");
            let _ = started.send(());
            std::future::pending().await
        })
    }

    fn validate_type(&self, _: String, _: String) -> Self::ValidateFuture {
        Box::pin(std::future::pending())
    }

    fn describe_type(&self, _: String, _: Option<String>, _: String) -> Self::DescribeFuture {
        Box::pin(std::future::pending())
    }

    fn supports_wake(&self) -> bool {
        true
    }

    fn on_completed(&self, _: ChildCompletion<()>, terminal_published: Box<dyn FnOnce() + Send>) {
        terminal_published();
    }
}

fn request() -> SubagentRequest {
    SubagentRequest {
        id: "child".to_owned(),
        prompt: String::new(),
        description: String::new(),
        subagent_type: "general-purpose".to_owned(),
        parent_session_id: "parent".to_owned(),
        parent_prompt_id: None,
        resume_from: None,
        cwd: None,
        runtime_overrides: Default::default(),
        run_in_background: true,
        surface_completion: false,
        await_to_completion: false,
        fork_context: false,
        owner: SubagentOwner::Task,
        cancel_token: CancellationToken::new(),
        spawn_root: Default::default(),
        tool_call_id: None,
    }
}

#[tokio::test(flavor = "current_thread")]
async fn send_active_message_freezes_parent_turn_before_first_poll() {
    let local = tokio::task::LocalSet::new();
    await_with_timeout(local.run_until(async {
        let (coordinator_sender, receiver) =
            xai_grok_tools::implementations::grok_build::task::coordinator::SubagentCoordinator::<
                SnapshotProbeRunner,
            >::channel();
        let backend = ChannelBackend::for_coordinator_session(coordinator_sender, "parent");
        let (child_cmd_tx, mut child_cmd_rx) = mpsc::unbounded_channel();
        let (receipt_sink, _receipt_stream) = mpsc::channel(1);
        let live_prompt_index =
            std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(7));
        let (started_tx, mut started_rx) = mpsc::unbounded_channel();
        let runner = SnapshotProbeRunner {
            child_cmd_tx,
            receipt_sink,
            handle_target_session_id: "child".to_owned(),
            force_queue_envelope: false,
            active_message_parent_session_id: "parent".to_owned(),
            live_prompt_index,
            started: started_tx,
        };
        let config = CoordinatorConfig {
            foreground_budget: TEST_TIMEOUT,
            ..Default::default()
        };
        let coordinator =
            xai_grok_tools::implementations::grok_build::task::coordinator::SubagentCoordinator::from_channel(
                receiver,
                runner,
                config,
            );
        let coordinator_task = tokio::task::spawn_local(coordinator.run());
        let spawn_task = tokio::task::spawn_local({
            let backend = backend.clone();
            async move { backend.spawn(request(), None).await }
        });
        await_with_timeout(started_rx.recv())
            .await
            .expect("probe child started");

        let mut send = Box::pin(backend.send_active_message(
            ActiveAgentMessageRequest::try_new("child", "follow up").expect("valid message"),
        ));
        let command = tokio::select! {
            outcome = &mut send => panic!("message completed before host response: {outcome:?}"),
            command = child_cmd_rx.recv() => command.expect("parent-message command"),
        };
        let SessionCommand::ParentAgentMessage {
            parent_telemetry_ctx,
            respond_to,
            ..
        } = command
        else {
            panic!("expected parent-message command");
        };
        assert_eq!(parent_telemetry_ctx.session_id, "parent");
        assert_eq!(
            *await_with_timeout(parent_telemetry_ctx.prompt_index.lock()).await,
            7,
        );
        respond_to
            .send(ActiveMessageAdmission::Rejected)
            .expect("admission future remains open");
        assert_eq!(
            await_with_timeout(send).await,
            ActiveAgentMessageOutcome::NotActiveOrFinalizing
        );

        coordinator_task.abort();
        spawn_task.abort();
    }))
    .await;
}

async fn rejected_delivery(
    target: &str,
    operation: ActiveAgentMessageOperation,
    force_queue_envelope: bool,
) -> (ActiveAgentMessageOutcome, bool) {
    let local = tokio::task::LocalSet::new();
    await_with_timeout(local.run_until(async {
        let (coordinator_sender, receiver) =
            xai_grok_tools::implementations::grok_build::task::coordinator::SubagentCoordinator::<
                SnapshotProbeRunner,
            >::channel();
        let backend = ChannelBackend::for_coordinator_session(coordinator_sender, "parent");
        let (child_cmd_tx, mut child_cmd_rx) = mpsc::unbounded_channel();
        let (receipt_sink, _receipt_stream) = mpsc::channel(1);
        let (started_tx, mut started_rx) = mpsc::unbounded_channel();
        let runner = SnapshotProbeRunner {
            child_cmd_tx,
            receipt_sink,
            handle_target_session_id: target.to_owned(),
            force_queue_envelope,
            active_message_parent_session_id: "parent".to_owned(),
            live_prompt_index: std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0)),
            started: started_tx,
        };
        let coordinator = xai_grok_tools::implementations::grok_build::task::coordinator::SubagentCoordinator::from_channel(
            receiver,
            runner,
            CoordinatorConfig {
                foreground_budget: TEST_TIMEOUT,
                ..Default::default()
            },
        );
        let coordinator_task = tokio::task::spawn_local(coordinator.run());
        let spawn_task = tokio::task::spawn_local({
            let backend = backend.clone();
            async move { backend.spawn(request(), None).await }
        });
        await_with_timeout(started_rx.recv())
            .await
            .expect("probe child started");

        // Poll send on the LocalSet while this task waits for the child command.
        // A pinned-but-unpolled future deadlocks Steer dispatch on current_thread.
        let send_task = tokio::task::spawn_local({
            let backend = backend.clone();
            async move {
                backend
                    .send_active_message(
                        ActiveAgentMessageRequest::try_new_with_operation(
                            "child",
                            "follow up",
                            operation,
                        )
                        .expect("valid message"),
                    )
                    .await
            }
        });
        let (outcome, dispatched) = if target == "child"
            && matches!(
                operation,
                ActiveAgentMessageOperation::Steer | ActiveAgentMessageOperation::Interject
            )
            && !force_queue_envelope
        {
            let command = await_with_timeout(child_cmd_rx.recv())
                .await
                .expect("Steer command dispatched");
            let SessionCommand::ParentAgentMessage { respond_to, .. } = command else {
                panic!("expected parent-message command");
            };
            respond_to
                .send(ActiveMessageAdmission::Rejected)
                .expect("admission future remains open");
            (
                await_with_timeout(send_task).await.expect("send task"),
                true,
            )
        } else {
            let outcome = await_with_timeout(send_task).await.expect("send task");
            (outcome, child_cmd_rx.try_recv().is_ok())
        };
        coordinator_task.abort();
        spawn_task.abort();
        (outcome, dispatched)
    }))
    .await
}

#[tokio::test]
async fn target_mismatch_rejects_without_dispatch() {
    let actual =
        rejected_delivery("different-child", ActiveAgentMessageOperation::Queue, false).await;
    assert_eq!(
        actual,
        (ActiveAgentMessageOutcome::NotActiveOrFinalizing, false)
    );
}

#[tokio::test]
async fn matched_steer_dispatches_to_the_child_host() {
    let actual = rejected_delivery("child", ActiveAgentMessageOperation::Steer, false).await;
    assert_eq!(
        actual,
        (ActiveAgentMessageOutcome::NotActiveOrFinalizing, true)
    );
}

#[tokio::test]
async fn matched_interject_dispatches_to_the_child_host() {
    let actual = rejected_delivery("child", ActiveAgentMessageOperation::Interject, false).await;
    assert_eq!(
        actual,
        (ActiveAgentMessageOutcome::NotActiveOrFinalizing, true)
    );
}

#[tokio::test]
async fn malformed_operation_pair_is_unsupported_and_uncommitted() {
    let actual = rejected_delivery("child", ActiveAgentMessageOperation::Steer, true).await;
    assert_eq!(actual, (ActiveAgentMessageOutcome::Unsupported, false));
}

#[tokio::test]
async fn session_thread_exit_zero_timeout_is_a_single_observation() {
    let (tx, rx) = std::sync::mpsc::channel::<()>();
    let thread = SessionThread::from_handle(std::thread::spawn(move || {
        let _ = rx.recv();
    }));
    assert!(!await_session_thread_exit(&thread, std::time::Duration::ZERO).await);
    assert_eq!(
        UnpromotedResourceFate::from_thread_exit(false),
        UnpromotedResourceFate::Preserve
    );
    assert!(!UnpromotedResourceFate::Preserve.should_release());
    drop(tx);
}

#[tokio::test]
async fn finished_session_thread_releases_unpromoted_resources() {
    let thread = SessionThread::from_handle(std::thread::spawn(|| {}));
    assert!(await_session_thread_exit(&thread, std::time::Duration::from_secs(1)).await);
    assert!(UnpromotedResourceFate::from_thread_exit(true).should_release());
}

/// Pending-only control: the peer test never spawns a child, so nothing may
/// poll these futures.
struct RootProbeControl;

impl ChildControl for RootProbeControl {
    type ProgressFuture = LocalBoxFuture<SubagentProgress>;

    fn progress(&self) -> Self::ProgressFuture {
        Box::pin(std::future::pending())
    }

    fn send_active_message(
        &self,
        _delivery: ActiveAgentMessageDelivery,
    ) -> SendBoxFuture<ActiveMessageAdmission> {
        Box::pin(std::future::pending())
    }

    fn cancel(&self) {}
}

/// Serves [`ShellRootControl`]s over test channels, mirroring how the real
/// runner resolves roots on demand from the agent directory.
struct RootProbeRunner {
    sender_session_id: &'static str,
    sender_agent_id: xai_message_delivery_core::AgentId,
    sender_cmd_tx: mpsc::UnboundedSender<SessionCommand>,
    target_agent_id: xai_message_delivery_core::AgentId,
    target_cmd_tx: mpsc::UnboundedSender<SessionCommand>,
}

fn probe_root_control(
    cmd_tx: &mpsc::UnboundedSender<SessionCommand>,
    agent_id: xai_message_delivery_core::AgentId,
    session_id: &str,
) -> ShellRootControl {
    ShellRootControl::new(
        cmd_tx.clone(),
        agent_id,
        session_id.to_owned(),
        xai_message_delivery_core::AttemptId::mint(1),
        xai_grok_tools::implementations::grok_build::task::root_control::AgentMessageGeneration::mint(1),
        format!("{session_id} (/tmp)"),
    )
}

impl ChildRunner for RootProbeRunner {
    type Control = RootProbeControl;
    type RootControl = ShellRootControl;
    type CompletionData = ();
    type RunFuture = LocalBoxFuture<ChildRunOutput<()>>;
    type ValidateFuture = LocalBoxFuture<SubagentValidateTypeOutcome>;
    type DescribeFuture = LocalBoxFuture<SubagentDescribeOutcome>;

    fn run(&self, _request: ChildRunRequest<Self::Control>) -> Self::RunFuture {
        Box::pin(std::future::pending())
    }

    fn validate_type(&self, _: String, _: String) -> Self::ValidateFuture {
        Box::pin(std::future::pending())
    }

    fn describe_type(&self, _: String, _: Option<String>, _: String) -> Self::DescribeFuture {
        Box::pin(std::future::pending())
    }

    fn supports_wake(&self) -> bool {
        false
    }

    fn on_completed(&self, _: ChildCompletion<()>, terminal_published: Box<dyn FnOnce() + Send>) {
        terminal_published();
    }

    fn resolve_root(
        &self,
        agent_id: &xai_message_delivery_core::AgentId,
    ) -> Option<ShellRootControl> {
        if *agent_id == self.target_agent_id {
            Some(probe_root_control(
                &self.target_cmd_tx,
                self.target_agent_id.clone(),
                "root-b",
            ))
        } else {
            None
        }
    }

    fn resolve_root_session(&self, session_id: &str) -> Option<ShellRootControl> {
        if session_id == self.sender_session_id {
            Some(probe_root_control(
                &self.sender_cmd_tx,
                self.sender_agent_id.clone(),
                self.sender_session_id,
            ))
        } else {
            None
        }
    }
}

/// Root-to-root peer send, end to end through the real tool, coordinator and
/// [`ShellRootControl`]: the delivery must arrive as a `ParentAgentMessage`
/// on the target root's session channel and settle as accepted.
#[tokio::test(flavor = "current_thread")]
async fn peer_root_send_delivers_through_the_targets_session_channel() {
    use xai_grok_tools::implementations::grok_build::send_subagent_message::{
        SendSubagentMessageInput, SendSubagentMessageOutput, SendSubagentMessageTool,
    };
    use xai_grok_tools::implementations::grok_build::task::backend::SubagentBackendResource;
    use xai_grok_tools::implementations::grok_build::task::types::SubagentDepthCounter;

    let local = tokio::task::LocalSet::new();
    await_with_timeout(local.run_until(async {
        let (coordinator_sender, receiver) = SubagentCoordinator::<RootProbeRunner>::channel();
        let (root_a_cmd_tx, _root_a_cmd_rx) = mpsc::unbounded_channel();
        let (root_b_cmd_tx, mut root_b_cmd_rx) = mpsc::unbounded_channel();
        let runner = RootProbeRunner {
            sender_session_id: "root-a",
            sender_agent_id: xai_message_delivery_core::AgentId::mint(1),
            sender_cmd_tx: root_a_cmd_tx,
            target_agent_id: xai_message_delivery_core::AgentId::mint(2),
            target_cmd_tx: root_b_cmd_tx,
        };
        let config = CoordinatorConfig {
            foreground_budget: TEST_TIMEOUT,
            ..Default::default()
        };
        let coordinator = SubagentCoordinator::from_channel(receiver, runner, config);
        let coordinator_task = tokio::task::spawn_local(coordinator.run());
        let backend = ChannelBackend::for_coordinator_session(coordinator_sender, "root-a")
            .with_root_targets();

        let mut resources = xai_grok_tools::types::resources::Resources::new();
        resources.insert(SubagentDepthCounter(0));
        resources.insert(SubagentBackendResource(std::sync::Arc::new(backend)));
        let ctx = xai_grok_tools::types::tool_metadata::test_ctx(resources.into_shared());

        let input = SendSubagentMessageInput {
            subagent_id: xai_message_delivery_core::AgentId::mint(2).to_string(),
            text: "hello peer".to_owned(),
            delivery: None,
            queue: false,
        };
        let mut send = Box::pin(xai_tool_runtime::Tool::run(
            &SendSubagentMessageTool,
            ctx,
            input,
        ));
        let command = tokio::select! {
            output = &mut send => panic!(
                "tool completed before the target session replied: {:?}",
                output
            ),
            command = root_b_cmd_rx.recv() => command.expect("root-b command channel"),
        };
        let SessionCommand::ParentAgentMessage {
            delivery,
            receipt_sink,
            parent_telemetry_ctx,
            respond_to,
        } = command
        else {
            panic!("expected a parent-agent-message command");
        };
        assert_eq!("hello peer", delivery.message().text.as_ref());
        assert_eq!("root-a", delivery.message().sender_session_id);
        assert_eq!("root-a", parent_telemetry_ctx.session_id);
        assert!(
            !receipt_sink.is_closed(),
            "the root control's drain must hold the receipt channel open"
        );
        // The target session commits the admission lease when it accepts the
        // protected row, before replying (see the actor's parent-message path).
        assert!(
            delivery.commit_admission(|| ()).is_some(),
            "the target session commits the admission lease"
        );
        respond_to
            .send(ActiveMessageAdmission::Admitted)
            .expect("admission future remains open");
        let output = await_with_timeout(send).await.expect("tool run");
        assert!(
            matches!(output, SendSubagentMessageOutput::Accepted { .. }),
            "{output:?}"
        );
        coordinator_task.abort();
    }))
    .await;
}
