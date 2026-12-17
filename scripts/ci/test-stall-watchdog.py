#!/usr/bin/env python3
"""Stall watchdog for `cargo test` on CI.

The rust suite has frozen three times on the runner (2026-12-15 twice in
pager's file_search tests, and 2026-12-16 in xai-grok-telemetry's startup
spans test): the last test line prints, then the step sits silent for
hours until the job cap cancels it — no crash, no OOM message, nothing
actionable. A host-gated freeze like that is hard to reproduce on a dev
WSL, so the only way to diagnose it is to catch it in the act on the
runner.

Silence alone is not a freeze signal: linking a giant test binary or
compiling with no progress lines also goes quiet for many minutes, and
killing a busy compile would waste the very cache the retry needs. The
distinguishing signal is CPU: every observed freeze had the test binary
parked with zero CPU, while a silent link/compile pegs at least one core.
So a stall only counts when output has been silent for --stall-minutes
AND the child's process tree used under 5% of that wall-clock window.

When the pair fires, this wrapper prints a full post-mortem (process
tree, /proc status, per-thread state and wchan, and gdb `thread apply
all` backtraces when gdb is available), then spends --recheck-minutes
verifying the verdict. Any sign of life during that window — output
resumed, the child exiting, a scheduled (R-state) thread, CPU consumed,
or a worker whose exit dropped its ticks out of the tree sum — stands
the watchdog down to keep monitoring; only a tree that stays silent and
shows none of them is killed so the step fails fast instead of burning
the job budget.

Exit code: the child's exit code, or 124 when the watchdog killed it.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import threading
import time


def find_descendants(root_pid: int) -> dict[int, str]:
    """Map of pid -> cmdline for every live descendant of root_pid."""
    parents: dict[int, int] = {}
    cmdlines: dict[int, str] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            with open(f"/proc/{pid}/stat") as f:
                # Second field is the comm in parens; the rest is
                # "state ppid ...". Split conservatively on the last ')'.
                stat = f.read()
            rest = stat[stat.rindex(")") + 2 :].split()
            parents[pid] = int(rest[1])
            with open(f"/proc/{pid}/cmdline") as f:
                cmdlines[pid] = f.read().replace("\0", " ").strip()
        except (OSError, ValueError, IndexError):
            continue
    out: dict[int, str] = {}
    frontier = [root_pid]
    while frontier:
        pid = frontier.pop()
        for child, parent in parents.items():
            if parent == pid and child not in out:
                out[child] = cmdlines.get(child, "")
                frontier.append(child)
    return out


def cpu_ticks_for_tree(root_pid: int) -> float:
    """Sum of utime+stime (clock ticks) across the child and its descendants.

    Not monotonic: when a worker exits it takes its accumulated ticks out
    of the sum, so a later reading can be smaller than an earlier one.
    Callers must treat a negative window delta as work completed, never
    as a parked freeze.
    """
    total = 0.0
    for pid in [root_pid] + list(find_descendants(root_pid).keys()):
        try:
            with open(f"/proc/{pid}/stat") as f:
                stat = f.read()
            rest = stat[stat.rindex(")") + 2 :].split()
            # Field 14 utime and 15 stime; rest[0] is field 3 (state).
            total += float(rest[11]) + float(rest[12])
        except (OSError, ValueError, IndexError):
            continue
    return total


def any_tree_thread_running(root_pid: int) -> bool:
    """True if any thread of the child's tree is currently in R state.

    A starved runner can throttle a live compile below any CPU-share
    threshold, but the scheduler still puts its threads in R whenever it
    runs them; a parked freeze never shows one.
    """
    for pid in [root_pid] + list(find_descendants(root_pid).keys()):
        try:
            tasks = os.listdir(f"/proc/{pid}/task")
        except OSError:
            continue
        for tid in tasks:
            try:
                with open(f"/proc/{pid}/task/{tid}/stat") as f:
                    stat = f.read()
                if stat[stat.rindex(")") + 2 :].split()[0] == "R":
                    return True
            except (OSError, ValueError, IndexError):
                continue
    return False


def dump(pid: int, tag: str) -> None:
    print(f"\n===== WATCHDOG DUMP {tag} for pid {pid} =====", flush=True)
    try:
        print(flush=True)
        subprocess.run(
            ["ps", "-o", "pid,ppid,stat,etime,rss,vsz,nlwp,cmd", "--pid", str(pid)],
            check=False,
        )
    except Exception as e:  # noqa: BLE001 - diagnostics must never abort the dump
        print(f"ps failed: {e}", flush=True)

    descendants = find_descendants(pid)
    print(f"descendants: {len(descendants)}", flush=True)
    test_pids = []
    for child, cmdline in sorted(descendants.items()):
        print(f"  [{child}] {cmdline[:160]}", flush=True)
        if "/deps/" in cmdline or "cargo" in cmdline:
            test_pids.append(child)

    print(flush=True)
    print("== /proc summary ==", flush=True)
    for child in [pid] + test_pids:
        try:
            status = open(f"/proc/{child}/status").read()
            keep = [
                line
                for line in status.splitlines()
                if line.startswith(("State", "Threads", "VmRSS", "VmSize"))
            ]
            print(f"[{child}] " + " | ".join(keep), flush=True)
        except OSError:
            continue
    try:
        with open("/proc/meminfo") as f:
            head = [f.readline().strip() for _ in range(4)]
        print("meminfo: " + " | ".join(head), flush=True)
    except OSError:
        pass

    # Per-thread state and kernel wait channel: where every thread sleeps.
    # A frozen binary with zero output usually parks all threads on one
    # wchan, which names the syscall (futex, poll, read) and narrows the
    # pre-main hang vs mid-test hang question faster than a userland bt.
    print("== per-task state and wchan ==", flush=True)
    for child in [pid] + test_pids:
        try:
            tasks = sorted(
                int(t) for t in os.listdir(f"/proc/{child}/task") if t.isdigit()
            )
        except OSError:
            continue
        for tid in tasks:
            try:
                stat = open(f"/proc/{child}/task/{tid}/stat").read()
                state = stat[stat.rindex(")") + 2 :].split()[0]
                try:
                    wchan = open(f"/proc/{child}/task/{tid}/wchan").read().strip()
                except OSError:
                    wchan = "unreadable"
                print(f"  task [{child}/{tid}] state={state} wchan={wchan}", flush=True)
            except (OSError, ValueError, IndexError):
                continue
        try:
            fds = os.listdir(f"/proc/{child}/fd")
            print(f"  [{child}] open fds: {len(fds)}", flush=True)
        except OSError:
            pass
        try:
            with open(f"/proc/{child}/sched") as f:
                sched_head = "; ".join(f.readline().strip() for _ in range(2))
            print(f"  [{child}] sched: {sched_head}", flush=True)
        except OSError:
            pass

    gdb = shutil.which("gdb")
    if not gdb:
        print("gdb unavailable; skipping backtraces", flush=True)
        return
    # Ubuntu's yama ptrace_scope refuses a plain gdb attach ("Could not
    # attach to process"). GitHub-hosted runners ship passwordless sudo, so
    # lift the scope (best-effort) and run the attach under sudo; a local
    # non-CI host without sudo keeps the plain attach attempt.
    if shutil.which("sudo"):
        subprocess.run(
            ["sudo", "sysctl", "-w", "kernel.yama.ptrace_scope=0"],
            timeout=30,
            check=False,
        )
        gdb_prefix = ["sudo"]
        # Kernel-side stacks are root-only; grab them while sudo is here.
        for child in test_pids[:2]:
            try:
                with open(f"/proc/{child}/stack") as f:
                    print(f"== kernel stack [{child}] ==\n{f.read()}", flush=True)
            except OSError:
                pass
    else:
        gdb_prefix = []
    # Backtraces are where the answer lives; cap the gdb time so a giant
    # binary cannot stall the stall-report itself.
    for child in test_pids[:2]:
        print(f"== gdb thread backtraces for [{child}] ==", flush=True)
        try:
            subprocess.run(
                gdb_prefix
                + [
                    gdb,
                    "-p",
                    str(child),
                    "-batch",
                    "-ex",
                    "set pagination off",
                    "-ex",
                    "thread apply all bt 8",
                ],
                timeout=300,
                check=False,
            )
        except subprocess.TimeoutExpired:
            print("gdb timed out", flush=True)
    print(f"===== END WATCHDOG DUMP {tag} =====\n", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stall-minutes", type=float, default=6.0)
    parser.add_argument("--recheck-minutes", type=float, default=1.0)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    # argparse's REMAINDER keeps a leading `--` in the captured args, which
    # Popen would then treat as the executable, so split the separator here.
    argv = sys.argv[1:]
    if "--" in argv:
        split = argv.index("--")
        args = parser.parse_args(argv[:split])
        args.command = argv[split + 1 :]
    else:
        args = parser.parse_args(argv)

    if not args.command:
        parser.error("missing command (pass it after --)")

    # The child must lead its own process group so the kill reaches the
    # test binaries cargo spawns, not the whole runner step. bufsize=0 keeps
    # the pipe unbuffered so last_output tracks output as it is produced.
    child = subprocess.Popen(
        args.command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        bufsize=0,
    )
    assert child.stdout is not None

    last_output = time.monotonic()
    stall_reported = False
    killed = False
    output_since_check = False

    def relay() -> None:
        nonlocal last_output, output_since_check
        assert child.stdout is not None
        for chunk in iter(lambda: child.stdout.read(4096), b""):
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
            last_output = time.monotonic()
            output_since_check = True

    relay_thread = threading.Thread(target=relay, daemon=True)
    relay_thread.start()

    def stand_down(reason: str) -> None:
        # Parenthesized nonlocal lists need 3.13; CI runners ship 3.12.
        nonlocal stall_reported, busy_note_shown, shrunk_note_shown
        nonlocal cpu_at_window_start, window_start
        print(f"=== WATCHDOG: {reason} — standing down ===", flush=True)
        stall_reported = False
        busy_note_shown = False
        shrunk_note_shown = False
        # Re-arm so the next verdict measures fresh time; a later genuine
        # freeze can still fire after a false alarm.
        cpu_at_window_start = cpu_ticks_for_tree(child.pid)
        window_start = time.monotonic()

    stall_seconds = args.stall_minutes * 60
    ticks_per_second = os.sysconf("SC_CLK_TCK")
    # CPU share is measured over the window since the last output: every
    # observed freeze parked the binary at ~0%, while a silent link or
    # compile pegs at least one core. 5% is the separating line.
    cpu_at_window_start = cpu_ticks_for_tree(child.pid)
    window_start = time.monotonic()
    busy_note_shown = False
    shrunk_note_shown = False
    while True:
        if child.poll() is not None:
            relay_thread.join(timeout=10)
            return child.returncode
        now = time.monotonic()
        if output_since_check:
            # Fresh output restarts both the silence window and the CPU window.
            cpu_at_window_start = cpu_ticks_for_tree(child.pid)
            window_start = now
            output_since_check = False
            busy_note_shown = False
            shrunk_note_shown = False
        quiet = now - last_output
        if not stall_reported and quiet > stall_seconds:
            wall_delta = now - window_start
            cpu_delta = cpu_ticks_for_tree(child.pid) - cpu_at_window_start
            cpu_share = cpu_delta / ticks_per_second / wall_delta if wall_delta else 0.0
            if cpu_delta < 0:
                # The tree sum is not monotonic: a worker that exits (a
                # rustc finishing, a linker) takes its accumulated ticks
                # with it, so the delta goes negative. That is proof of
                # work completed, never of a freeze — CI round 13 read
                # -4521% here and killed a live compile 37 s before it
                # finished.
                if not shrunk_note_shown:
                    print(
                        f"=== WATCHDOG: silent for {quiet / 60:.1f} min; tree CPU "
                        f"sum shrank by {-cpu_delta / ticks_per_second:.0f}s "
                        f"(a worker exited after doing work) — treating it as progress ===",
                        flush=True,
                    )
                    shrunk_note_shown = True
                cpu_at_window_start = cpu_ticks_for_tree(child.pid)
                window_start = now
            elif cpu_share >= 0.05:
                # Silent but busy: a link or compile phase, not a freeze.
                if not busy_note_shown:
                    print(
                        f"=== WATCHDOG: silent for {quiet / 60:.1f} min but CPU "
                        f"share {cpu_share:.0%} — treating it as a quiet compile/link ===",
                        flush=True,
                    )
                    busy_note_shown = True
                # Re-arm the CPU window so each verdict measures fresh time
                # instead of diluting a freeze with an earlier busy phase.
                cpu_at_window_start = cpu_ticks_for_tree(child.pid)
                window_start = now
            else:
                stall_reported = True
                print(
                    f"\n=== WATCHDOG: no output for {quiet / 60:.1f} min and CPU "
                    f"share {cpu_share:.0%}; child still alive — dumping ===",
                    flush=True,
                )
                dump(child.pid, "first")
                # The recheck is a verdict, not a timer. A suite that
                # recovered during it — the compile finished and tests
                # are streaming — must survive; CI round 13 was killed
                # blind here while green test output poured.
                recheck_seconds = args.recheck_minutes * 60
                recheck_start = time.monotonic()
                recheck_cpu_start = cpu_ticks_for_tree(child.pid)
                saw_running_thread = False
                while time.monotonic() - recheck_start < recheck_seconds:
                    if child.poll() is not None or output_since_check:
                        break
                    if any_tree_thread_running(child.pid):
                        saw_running_thread = True
                        break
                    time.sleep(2)
                recheck_wall = time.monotonic() - recheck_start
                recheck_delta = cpu_ticks_for_tree(child.pid) - recheck_cpu_start
                recheck_share = (
                    recheck_delta / ticks_per_second / recheck_wall if recheck_wall else 0.0
                )
                if output_since_check:
                    stand_down("output resumed during recheck")
                elif child.poll() is not None:
                    pass  # the child finished; the loop above returns its code
                elif saw_running_thread or recheck_delta < 0:
                    stand_down(
                        "a worker exited after doing work"
                        if recheck_delta < 0
                        else "a scheduled thread"
                    )
                elif recheck_share >= 0.05:
                    stand_down(f"CPU share {recheck_share:.0%} during recheck")
                else:
                    print(
                        "=== WATCHDOG: still silent and idle after recheck — killing ===",
                        flush=True,
                    )
                    dump(child.pid, "second")
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                        killed = True
                    except OSError:
                        pass
        time.sleep(5)
        if killed and child.poll() is not None:
            return 124


if __name__ == "__main__":
    sys.exit(main())
