// Per-test-case module for the `pty_e2e` integration test crate.
#[allow(unused_imports)]
use crate::common::*;

/// Minimal mode has no shortcuts bar, so the double-press quit confirmation must show under the
/// prompt instead. The fork binds Quit to Ctrl+Q (double-press confirmation; Ctrl+C only
/// interrupts the running turn), so the presses below are Ctrl+Q.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
#[ignore = "PTY e2e against the built pager binary; run cargo test -p xai-grok-pager-pty-harness --test pty_e2e_minimal -- --ignored; review 2027-01"]
async fn minimal_ctrl_c_arms_and_quits() {
    let content = ContentController::start().await.expect("start content");
    let mut harness = spawn_minimal(&content);
    wait_minimal_ready(&mut harness);

    // First Ctrl+Q arms quit and shows the hint under the prompt
    harness.inject_keys(b"\x11").expect("inject Ctrl+Q");
    harness
        .wait_for_text("再按一次以退出", Duration::from_secs(5))
        .unwrap_or_else(|e| {
            panic!(
                "quit-confirmation hint expected after first Ctrl+Q: {e}\nscreen:\n{}",
                harness.screen_contents()
            )
        });

    // Second Ctrl+Q within the confirm window exits the process.
    harness.inject_keys(b"\x11").expect("inject Ctrl+Q again");
    let exit = harness
        .wait_exit_code(Duration::from_secs(5))
        .expect("wait for minimal pager exit");
    assert!(
        matches!(exit, PtyExitPoll::Exited(_) | PtyExitPoll::PendingStatus),
        "second Ctrl+C should quit minimal, got {exit:?}\nscreen:\n{}",
        harness.screen_contents()
    );
}
