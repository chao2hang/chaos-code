#!/usr/bin/env python3
"""Stall watchdog for `cargo test` on CI.

The rust job has frozen twice at the same suite position (2026-12-15
18:35:45Z and earlier at 00:15:59Z): the last test line prints, then the
step sits silent for hours until the job cap cancels it — no crash, no
OOM message, nothing actionable. A host-gated freeze like that cannot be
reproduced on a dev WSL, so the only way to diagnose it is to catch it
in the act on the runner.

This wrapper relays child output live, and when output stops for
--stall-minutes while the child is still alive it prints a full
post-mortem (process tree, /proc status, wchan, and gdb `thread apply
all` backtraces when gdb is available), waits --recheck-minutes for a
second sample, then kills the child so the step fails fast instead of
burning the job budget.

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

    gdb = shutil.which("gdb")
    if not gdb:
        print("gdb unavailable; skipping backtraces", flush=True)
        return
    # Backtraces are where the answer lives; cap the gdb time so a giant
    # binary cannot stall the stall-report itself.
    for child in test_pids[:2]:
        print(f"== gdb thread backtraces for [{child}] ==", flush=True)
        try:
            subprocess.run(
                [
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
    parser.add_argument("--stall-minutes", type=float, default=15.0)
    parser.add_argument("--recheck-minutes", type=float, default=5.0)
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

    def relay() -> None:
        nonlocal last_output
        assert child.stdout is not None
        for chunk in iter(lambda: child.stdout.read(4096), b""):
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
            last_output = time.monotonic()

    relay_thread = threading.Thread(target=relay, daemon=True)
    relay_thread.start()

    stall_seconds = args.stall_minutes * 60
    while True:
        if child.poll() is not None:
            relay_thread.join(timeout=10)
            return child.returncode
        quiet = time.monotonic() - last_output
        if not stall_reported and quiet > stall_seconds:
            stall_reported = True
            print(
                f"\n=== WATCHDOG: no output for {quiet / 60:.1f} min; "
                f"child still alive — dumping ===",
                flush=True,
            )
            dump(child.pid, "first")
            time.sleep(args.recheck_minutes * 60)
            if child.poll() is None:
                print("=== WATCHDOG: still silent; second sample ===", flush=True)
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
