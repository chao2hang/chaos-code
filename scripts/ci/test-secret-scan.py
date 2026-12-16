#!/usr/bin/env python3
"""Fixtures for `scripts/ci/secret-scan.sh`.

The scanner's content rules lean on ERE interval quantifiers (`{20,}` and
friends), and on 2026-12-16 the release gate's full battery proved that no
environment the repository trusted was executing them: the Debian trixie mawk
(1.3.4 20250131) turns `{n,}` into a near-`{0,}` so every rule over-fires,
while the mawk on GitHub runners and in the verify container treats the braces
as literals, so no rule fires at all -- that scan reported `clean (4878
files)` with a 25-character `sk-` fixture on disk (see
`crates/codegen/xai-grok-telemetry/src/external/tests.rs` and
`docs/ci-test-debt.md`, 2026-12-16 entry four). A security check that
silently stops matching is the failure mode the scanner's own header names as
the worst case, so these fixtures pin both directions:

- a canary shaped like every rule class must be caught, with file and line;
- a token below the quantifier floor must stay quiet, because a scanner that
  cries wolf on `sk-abc` gets its allowlist extended within a week;
- the `secret-scan:allow` pragma and the placeholder markers must suppress.

On its first run the canary caught a third blindness path that stacked on the
mawk ones: the binary-skip check passed `grep -q $'\0'`, and bash cannot put
a NUL in an argv string, so that was an empty pattern matching every
non-empty file -- every small text file was skipped as "binary". The
`grep -qI ''` replacement then opened a fourth: under pipefail, any file
bigger than the pipe buffer SIGPIPEd cat and 141 read as "binary", so large
text files were skipped too -- pinned below by a canary past the 8 KiB head
window. The check is now a pure-bash NUL probe that no pipeline component
can flip, and when a canary still escapes, the failure dumps the resolved
path and version of every tool in the pipeline: the suite's first CI round
on GitHub's ubuntu-26.04 image (run 49855161911) escaped while the
resolute archive's grep 3.12 and gawk 5.3.2 passed these same probes under
Debian's coreutils, so the environment itself had to become part of the
report. The dump then named the culprit: that image ships uutils
coreutils 0.10.0 as head/cat, and the old `grep -qI ''` check could not
survive its exit-code noise under pipefail.

Run them wherever the scan itself runs: an awk that cannot do intervals fails
the canary (mawk-as-literals) or the floor (mawk-20250131), and the failure
names the environment rather than letting a clean verdict through.

    python3 scripts/ci/test-secret-scan.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCANNER = HERE / "secret-scan.sh"


def scan(files: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Run the scanner in --stdin mode, the way nothing on this repo does by half-measures."""
    return subprocess.run(
        ["bash", str(SCANNER), "--stdin"],
        input="".join(f"{name}\n" for name in files),
        cwd=cwd,
        capture_output=True,
        text=True,
    )


def toolchain_dump() -> str:
    """Resolved path and version of everything the content rules run through.

    A canary that escapes is an environment claim, not just a failure: the
    first CI round on GitHub's ubuntu-26.04 image escaped with the same
    grep/gawk binaries passing these probes under Debian, so the report has
    to carry the environment with it.
    """
    lines = []
    for tool, args in (
        ("bash", ("--version",)),
        ("cat", ("--version",)),
        ("head", ("--version",)),
        ("grep", ("--version",)),
        ("awk", ("-W", "version")),
        ("gawk", ("-W", "version")),
    ):
        path = shutil.which(tool)
        if path is None:
            lines.append(f"{tool}: not on PATH")
            continue
        proc = subprocess.run(
            (path, *args), capture_output=True, text=True, timeout=15
        )
        first = (proc.stdout or proc.stderr).strip().splitlines()
        lines.append(f"{tool}: {path} [{first[0] if first else 'no version output'}]")
    return "\n".join(lines)


@unittest.skipIf(os.name == "nt", "the scanner is a bash script")
class SecretScanTests(unittest.TestCase):
    """The scanner is driven over a generated tree; the repository is read-only."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tree = Path(self._tmp.name)
        (self.tree / "src").mkdir()

    def write(self, rel: str, body: str) -> None:
        path = self.tree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    def assert_caught(self, rel: str, proc: subprocess.CompletedProcess) -> None:
        self.assertNotEqual(
            proc.returncode, 0, f"canary escaped\nstdout: {proc.stdout}\ntoolchain:\n{toolchain_dump()}"
        )
        self.assertIn(rel, proc.stderr)
        self.assertRegex(proc.stderr, r"line \d+")
        self.assertNotIn("sk-supersecret", proc.stderr, "findings must print line numbers only")

    # -- the canary has to be caught ------------------------------------------------------

    def test_every_rule_class_bites(self):
        # One hit per content rule class the incident actually exercised: the
        # bearer header, the sk- key, and the screaming env-var dump. Any awk
        # that treats `{n,}` as literals fails here with zero findings.
        self.write(
            "src/config.rs",
            'let conf = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789";\n'  # secret-scan:allow: deliberate canary -- shape alone cannot tell a fixture from a leak.
            'let key = "sk-abcdefghijklmnopqrstuvwxyz0123456789";\n'  # secret-scan:allow: deliberate canary -- shape alone cannot tell a fixture from a leak.
            "XAI_API_KEY=abcdefghijklmnopqrstuvwxyz012345\n",  # secret-scan:allow: deliberate canary -- shape alone cannot tell a fixture from a leak.
        )
        proc = scan(["src/config.rs"], self.tree)
        self.assert_caught("src/config.rs", proc)

    def test_line_numbers_are_reported_without_the_match(self):
        # Findings print paths and line numbers only; the matched text stays
        # out of the report so a CI log cannot become the spread it prevents.
        self.write("src/one.rs", 'let a = "sk-abcdefghijklmnopqrstuvwxyz0123456789";\n')  # secret-scan:allow: deliberate canary -- shape alone cannot tell a fixture from a leak.
        self.write("src/two.rs", 'let b = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345";\n')  # secret-scan:allow: deliberate canary -- shape alone cannot tell a fixture from a leak.
        proc = scan(["src/one.rs", "src/two.rs"], self.tree)
        self.assertEqual(proc.returncode, 1, f"canary escaped\nstdout: {proc.stdout}\ntoolchain:\n{toolchain_dump()}")
        self.assertIn("src/one.rs", proc.stderr)
        self.assertIn("src/two.rs", proc.stderr)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", proc.stderr)

    # -- the floor must hold ---------------------------------------------------------------

    def test_tokens_below_the_quantifier_floor_stay_quiet(self):
        # The incident's false-positive side: mawk 20250130+ turns `{20,}` into
        # a near-`{0,}`, so `sk-abc`, `Bearer wrong` and `KEY=...` all fired.
        # A scanner that cries wolf here gets its allowlist extended until it
        # protects nothing, which is how the silent-death side went unnoticed
        # for as long as it did.
        self.write(
            "src/short.rs",
            'let model = "sk-byok-test-value";\n'
            'let hdr = "Proxy-Authorization: Bearer wrong";\n'
            "XAI_API_KEY=...\n",
        )
        proc = scan(["src/short.rs"], self.tree)
        self.assertEqual(proc.returncode, 0, f"floor leaked\nstderr: {proc.stderr}")

    def test_clean_tree_reports_the_file_count(self):
        self.write("src/fine.rs", "fn main() {}\n")
        proc = scan(["src/fine.rs"], self.tree)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("clean (1 files)", proc.stdout)

    # -- the exemptions must suppress -----------------------------------------------------

    def test_pragma_on_the_line_above_suppresses(self):
        # The mechanism the telemetry fixture uses: annotate the line above so
        # rustfmt never has to accommodate a trailing comment.
        self.write(
            "src/fixture.rs",
            "        // secret-scan:allow: deliberately sk-shaped model_id fixture\n"
            '        model_id: "sk-supersecretmodeltoken000".into(),\n',
        )
        proc = scan(["src/fixture.rs"], self.tree)
        self.assertEqual(proc.returncode, 0, f"pragma ignored\nstderr: {proc.stderr}")

    def test_pragma_on_the_matching_line_suppresses(self):
        self.write("src/inline.rs", 'let key = "sk-abcdefghijklmnopqrstuvwxyz0123456789"  # secret-scan:allow\n')
        proc = scan(["src/inline.rs"], self.tree)
        self.assertEqual(proc.returncode, 0, f"pragma ignored\nstderr: {proc.stderr}")

    def test_placeholder_marker_suppresses(self):
        self.write("src/marker.rs", 'let key = "sk-FAKEabcdefghijklmnopqrstuvwxyz0123456789";\n')
        proc = scan(["src/marker.rs"], self.tree)
        self.assertEqual(proc.returncode, 0, f"marker ignored\nstderr: {proc.stderr}")

    # -- the path shapes stay live --------------------------------------------------------

    def test_credential_path_shape_is_flagged(self):
        # The PATH_RE half runs through grep, not awk, so it never depended on
        # interval support -- pin it anyway: this is the rule that catches a
        # committed private key regardless of what the content half is doing.
        self.write("id_ed25519", "-----BEGIN OPENSSH PRIVATE KEY-----\n")  # secret-scan:allow: deliberate path-rule fixture body -- shape alone cannot tell a fixture from a leak.
        proc = scan(["id_ed25519"], self.tree)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("credential path", proc.stderr)

    def test_missing_files_are_skipped_not_fatal(self):
        self.write("src/real.rs", "fn main() {}\n")
        proc = scan(["src/real.rs", "src/gone.rs"], self.tree)
        self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")
        # The banner counts listed files, scanned or not; only the verdict matters here.
        self.assertIn("secret-scan: clean", proc.stdout)

    def test_nul_containing_files_are_skipped_as_binary(self):
        # The binary skip is what keeps a lockfile or notice blob out of the
        # content rules; pin that it still skips. The canary sits in front of
        # the NUL so the test discriminates: if the skip ever regresses, the
        # sk- rule bites and this goes red.
        (self.tree / "src" / "blob.bin").write_bytes(
            b"sk-abcdefghijklmnopqrstuvwxyz0123456789\x00\x01\x02"  # secret-scan:allow: deliberate canary -- shape alone cannot tell a fixture from a leak.
        )
        proc = scan(["src/blob.bin"], self.tree)
        self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")

    def test_large_text_files_are_not_skipped_as_binary(self):
        # The fourth blindness path: under pipefail the old binary check
        # (`cat | head -c 8192 | grep -qI ''`) turned any file bigger than
        # the pipe buffer into a cat SIGPIPE (141), which read as "binary"
        # and skipped it. The canary sits past the 8 KiB head window, so
        # this also proves the scan reads the whole file, not the first
        # chunk. Caught locally with a 330 KB fixture on 2026-12-17.
        (self.tree / "src" / "big.rs").write_text(
            "let filler = 0;\n" * 7000
            + 'let k = "sk-abcdefghijklmnopqrstuvwxyz0123456789";\n',  # secret-scan:allow: deliberate canary -- shape alone cannot tell a fixture from a leak.
            encoding="utf-8",
        )
        proc = scan(["src/big.rs"], self.tree)
        self.assertNotEqual(proc.returncode, 0, f"large canary escaped\nstdout: {proc.stdout}\ntoolchain:\n{toolchain_dump()}")
        self.assertIn("src/big.rs", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
