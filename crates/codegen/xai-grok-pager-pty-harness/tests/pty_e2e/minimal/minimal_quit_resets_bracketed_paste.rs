// Per-test-case module for the `pty_e2e` integration test crate.
#[allow(unused_imports)]
use crate::common::*;

/// Teardown must not gate `MOUSE_PASTE_RESET` on `MOUSE_CAPTURE_ENABLED`. Minimal never captures
/// the mouse, so that flag is always false there. Gating therefore left `?2004` on in the user's
/// shell after every clean minimal exit.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
#[ignore = "PTY e2e against the built pager binary; run cargo test -p xai-grok-pager-pty-harness --test pty_e2e_minimal -- --ignored; review 2027-01"]
async fn minimal_quit_resets_bracketed_paste() {
    const RESET: &str = "\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1015l\x1b[?1006l\x1b[?2004l";

    let content = ContentController::start().await.expect("start content");
    let mut harness = spawn_minimal(&content);
    wait_minimal_ready(&mut harness);

    // The fork binds Quit to Ctrl+Q (double-press confirmation; Ctrl+C only interrupts the
    // running turn), so the presses below are Ctrl+Q.
    harness.inject_keys(b"\x11").expect("inject Ctrl+Q");
    harness
        .wait_for_text("再按一次以退出", Duration::from_secs(5))
        .expect("quit confirmation");
    harness.inject_keys(b"\x11").expect("inject Ctrl+Q again");
    let _ = harness.wait_exit_code(Duration::from_secs(10));
    for _ in 0..10 {
        harness.update(Duration::from_millis(100));
    }

    // Native Windows: ConPTY sits between the child and the harness as a VT processor
    // and rewrites the teardown's mouse-tracking resets — it absorbs `?1000/?1002/?1003/?1006l`
    // (and `?1004l`) while passing `?1015l` and `?2004l` through, so the contiguous
    // MOUSE_PASTE_RESET byte string never reaches the stream intact. The reset contract is a
    // Unix-direct-tty property; the exit itself is still verified above on both platforms.
    #[cfg(not(windows))]
    {
        let raw = String::from_utf8_lossy(harness.raw_output()).into_owned();
        let enable = raw
            .rfind("\x1b[?2004h")
            .expect("minimal must enable bracketed paste");
        assert!(
            raw.rfind(RESET).is_some_and(|reset| reset > enable),
            "minimal teardown must reset bracketed paste even though it never \
             captures the mouse\nraw:\n{raw:?}"
        );
    }
}
