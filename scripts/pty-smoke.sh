#!/usr/bin/env bash
# Real-terminal smoke for the pager TUI: the entry point CI uses to run the
# #[ignore]d PTY e2e family.
#
# The smoke family -- 49 #[ignore]d cases in the 37 per-case modules the
# pty_e2e_smoke target includes (tests/pty_e2e/) -- boots
# the real `chaos` binary inside a pseudo-terminal, so ordinary `cargo test`
# skips it: the cases are #[ignore]d and upstream opts in from Bazel, which this
# fork does not carry. Until this script existed nothing in the repository ran
# them -- no workflow, no gate -- which is how a broken welcome screen, quit
# path or keymap could land with every CI job green.
#
# Four libtest workers on purpose: the family header caps this process-heavy
# suite at four concurrent PTYs (tests/pty_e2e_smoke.rs).
#
# Not covered here: the sibling PTY families (leader_pty_e2e,
# scripted_scenarios, scroll_matrix_curated, the other per-family targets the
# harness Cargo.toml declares) stay opt-in; run each the
# way its #[ignore] reason says.

set -euo pipefail

cd "$(dirname "$0")/.."

cargo build --locked -p xai-grok-pager-bin --bin chaos

# The harness checks PAGER_BINARY from the test binary's own working directory
# (the harness crate root), so a repo-relative path never resolves there; hand
# it an absolute path.
binary="$(cd "${CARGO_TARGET_DIR:-target}" && pwd -P)/debug/chaos"
if [ ! -f "$binary" ] && [ -f "${binary}.exe" ]; then
  binary="${binary}.exe"
fi
if [ ! -f "$binary" ]; then
  echo "pty-smoke: expected the chaos binary at ${binary}" >&2
  exit 2
fi

PAGER_BINARY="$binary" cargo test --locked -p xai-grok-pager-pty-harness --test pty_e2e_smoke -- --ignored --test-threads=4
