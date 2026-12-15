//! Root-side delivery control for messages that target a resident root
//! session (peer sessions, and descendants messaging their root).
//!
//! `ShellChildRunner::resolve_root` builds one of these per resident root.
//! `deliver` mirrors [`ShellChildRuntime::send_active_message`]: the envelope
//! goes through the target session's [`MessageDeliveryHandle`], which admits
//! it via `SessionCommand::ParentAgentMessage` and steers a running turn at
//! its next safe point.
//!
//! Receipt ownership: a per-control receipt drain keeps the sink open for the
//! control's lifetime and records settlement telemetry when each injected
//! turn completes. The drain is fire-and-forget on purpose — the sending
//! tool call resolves on admission, never on the target's turn result.

use tokio::sync::mpsc;
use xai_grok_tools::implementations::grok_build::task::coordinator::{
    ActiveMessageAdmission, SendBoxFuture,
};
use xai_grok_tools::implementations::grok_build::task::root_control::{
    AgentMessageGeneration, RootControl, RootReceiptSink, UserInputGeneration,
};
use xai_grok_tools::implementations::grok_build::task::types::ActiveAgentMessageDelivery;
use xai_message_delivery_core::{AgentId, AttemptId, DeliveryEnvelope};

use super::prompt_turn_receipt::{ACTIVE_MESSAGE_RECEIPT_CAPACITY, PromptTurnReceipt};
use crate::session::SessionCommand;
use crate::session::message_delivery::{
    CoordinatorAgentDeliveryGrant, MessageDeliveryHandle, agent_delivery_identity,
};

/// Newtype over the raw receipt channel: both [`RootReceiptSink`] and
/// `mpsc::Sender` are foreign to this crate, so the impl needs a local type.
#[derive(Clone)]
pub(crate) struct RootReceiptChannel {
    sender: mpsc::Sender<PromptTurnReceipt>,
}

impl RootReceiptSink for RootReceiptChannel {
    fn is_closed(&self) -> bool {
        self.sender.is_closed()
    }
}

pub(crate) struct ShellRootControl {
    message_delivery: MessageDeliveryHandle,
    agent_id: AgentId,
    session_id: String,
    attempt_id: AttemptId,
    generation: AgentMessageGeneration,
    label: String,
    receipt_sink: mpsc::Sender<PromptTurnReceipt>,
}

impl ShellRootControl {
    /// Build the control and start its receipt drain. The drain ends when the
    /// last sender clone drops (coordinator idle removal plus every in-flight
    /// delivery), so a retired session cannot hold a task open.
    pub(crate) fn new(
        cmd_tx: mpsc::UnboundedSender<SessionCommand>,
        agent_id: AgentId,
        session_id: String,
        attempt_id: AttemptId,
        generation: AgentMessageGeneration,
        label: String,
    ) -> Self {
        let (receipt_sink, receipt_rx) = mpsc::channel(ACTIVE_MESSAGE_RECEIPT_CAPACITY);
        tokio::spawn(drain_root_receipts(receipt_rx));
        Self {
            message_delivery: MessageDeliveryHandle::new(cmd_tx, session_id.clone()),
            agent_id,
            session_id,
            attempt_id,
            generation,
            label,
            receipt_sink,
        }
    }
}

impl RootControl for ShellRootControl {
    type ReceiptSink = RootReceiptChannel;

    fn agent_id(&self) -> &AgentId {
        &self.agent_id
    }

    fn session_id(&self) -> &str {
        &self.session_id
    }

    fn attempt_id(&self) -> &AttemptId {
        &self.attempt_id
    }

    fn generation(&self) -> AgentMessageGeneration {
        self.generation
    }

    /// Peer delivery is agent-originated, never human-input steering, so no
    /// human-input epoch applies on this route.
    fn user_input_generation(&self) -> UserInputGeneration {
        UserInputGeneration::new(0)
    }

    fn label(&self) -> &str {
        &self.label
    }

    fn receipt_sink(&self) -> Self::ReceiptSink {
        RootReceiptChannel {
            sender: self.receipt_sink.clone(),
        }
    }

    fn deliver(
        &self,
        delivery: ActiveAgentMessageDelivery,
    ) -> SendBoxFuture<ActiveMessageAdmission> {
        let message_delivery = self.message_delivery.clone();
        let receipt_sink = self.receipt_sink.clone();
        let message = delivery.message().clone();
        let envelope = DeliveryEnvelope::from_agent(
            xai_message_delivery_core::Operation::from(delivery.operation()),
            message.text.clone(),
            agent_delivery_identity(message.message_id.clone()),
            CoordinatorAgentDeliveryGrant::new(
                self.session_id.clone(),
                self.agent_id.clone(),
                self.generation,
                delivery,
            ),
        );
        let parent_telemetry_ctx = xai_grok_telemetry::TelemetryCtx::new(
            message.sender_session_id.clone(),
            std::sync::Arc::new(tokio::sync::Mutex::new(0usize)),
        );
        Box::pin(async move {
            message_delivery
                .send(envelope, receipt_sink, parent_telemetry_ctx)
                .await
        })
    }
}

/// Keep the receipt sink drained and settle each admission's telemetry when
/// the target session's injected turn completes. Ending on channel close is
/// correct: the last sender clone only drops after the coordinator stops
/// routing new messages through this control.
async fn drain_root_receipts(mut receipt_rx: mpsc::Receiver<PromptTurnReceipt>) {
    while let Some(receipt) = receipt_rx.recv().await {
        tokio::spawn(settle_root_receipt(receipt));
    }
}

async fn settle_root_receipt(receipt: PromptTurnReceipt) {
    use crate::session::telemetry::ActiveAgentMessageSettlementStatus;
    let status = match receipt.result.await {
        Ok(Ok(_)) => ActiveAgentMessageSettlementStatus::Completed,
        Ok(Err(_)) => ActiveAgentMessageSettlementStatus::Failed,
        Err(_) => ActiveAgentMessageSettlementStatus::ReceiptClosed,
    };
    crate::session::telemetry::record_settlement(Some(receipt.telemetry), status).await;
}
