#[allow(unused_imports)]
use super::common::*;

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
#[ignore = "PTY e2e against the built pager binary; run cargo test -p xai-grok-pager-pty-harness --test pty_e2e_smoke -- --ignored; review 2027-01"]
async fn plan_revise_empty_enter_does_not_approve() {
    let content = ContentController::start().await.expect("start content");
    content.set_response(format!("{MOCK_RESPONSE_SENTINEL} first turn done."));

    let binary = pager_binary().expect("resolve pager binary");
    let mut harness = PtyHarness::spawn_with_content_env_in_dir(
        &binary,
        DEFAULT_ROWS,
        DEFAULT_COLS,
        &content,
        &["--yolo", "--trust", "--no-leader"],
        &[],
        Some(content.home()),
    )
    .expect("spawn pager");

    harness
        .wait_for_text(WELCOME_SCREEN_SENTINEL, WELCOME_TIMEOUT)
        .expect("welcome");
    harness.inject_keys(b"go\r").expect("first turn");
    harness
        .wait_for_text(MOCK_RESPONSE_SENTINEL, Duration::from_secs(40))
        .expect("first turn streams");
    harness
        .wait_for_turn_idle(Duration::from_secs(20))
        .expect("first turn idle");

    let dir = session_dir(&content, &mut harness);
    std::fs::write(dir.join("plan.md"), plan_body("REV", 8)).expect("seed plan.md");

    let _expectation = expect_tool_turn(&content, "call_plan_rev", "exit_plan_mode", "{}".into());
    harness
        .inject_keys(b"present the plan\r")
        .expect("submit plan prompt");
    harness
        .wait_for_text("等待计划批准", Duration::from_secs(60))
        .unwrap_or_else(|e| {
            panic!(
                "plan approval never parked: {e}\nscreen:\n{}",
                harness.screen_contents()
            )
        });
    // A fixed sleep after first paint raced suite load: Enter on Preview
    // opens comment mode instead of toasting, so wait until the preview
    // chrome is stable before walking focus to the prompt.
    harness
        .wait_until_stable(
            "plan approval preview interactive",
            Duration::from_secs(20),
            Duration::from_millis(250),
            |h| h.contains_text("请求修改") && h.contains_text("等待计划批准"),
        )
        .unwrap_or_else(|e| {
            panic!(
                "plan approval preview never settled: {e}\nscreen:\n{}",
                harness.screen_contents()
            )
        });

    // The composer is reached from the preview with Tab (RowWalk, same walk
    // the question card uses) or `s`; both focus the revise prompt without
    // closing the viewer. Tab is used here as the universal surface-walk key.
    harness
        .inject_keys(b"\t")
        .expect("Tab focuses revise prompt");
    harness
        .wait_for_text("a:批准", Duration::from_secs(10))
        .unwrap_or_else(|e| {
            panic!(
                "revise prompt must take focus (empty-draft footer a:批准): {e}\nscreen:\n{}",
                harness.screen_contents()
            )
        });

    harness.inject_keys(b"\r").expect("empty Enter");
    // Empty-draft Enter nudges instead of approving: the toast names the
    // revision path and the approval view stays parked. 'a' is the approve
    // key (footer and docs both teach it); Enter sends revision notes or
    // nudges when the draft is empty.
    harness
        .wait_for_text(
            "Type revision notes, or press a to approve.",
            Duration::from_secs(10),
        )
        .unwrap_or_else(|e| {
            panic!(
                "empty Enter must toast a nudge, not approve: {e}\nscreen:\n{}",
                harness.screen_contents()
            )
        });
    let screen = harness.screen_contents();
    assert!(
        screen.contains("等待计划批准"),
        "nudged Enter must leave plan approval open; screen:\n{screen}"
    );
    assert!(
        !harness
            .full_text()
            .contains("Plan approved · plan mode off"),
        "empty Enter must not approve; screen:\n{screen}"
    );
    assert!(
        !screen.contains("panicked"),
        "pager panicked\nscreen:\n{screen}"
    );

    harness.quit().expect("clean quit");
}
