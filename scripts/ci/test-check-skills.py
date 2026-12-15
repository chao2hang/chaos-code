#!/usr/bin/env python3
"""Fixtures for `check-skills.py`.

Every case pins one decision the gate makes. The cases that a broken checker could
satisfy by finding nothing carry a second half that has to fire: `--list` showing the
skill proves the scanner walked the tree at all, and the pass/fail pair around the
description cap pins the engine-exact rule (over 1024 bytes *and* over 1024
characters is a cut; wide text over 1024 bytes but within 1024 characters survives
whole, because that is what `cap_string` actually does in the loader).

    python3 scripts/ci/test-check-skills.py

Where the host has PyYAML, the ok case is additionally cross-checked: the guard's
hand-written scalar extraction has to agree with `yaml.safe_load` on the same
frontmatter. Without PyYAML the assertion is skipped, and the run says which mode
it ran in.
"""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check-skills.py")

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover - depends on the host
    yaml = None


def run(root: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *extra],
        capture_output=True, text=True, encoding="utf-8",
    )


def skill_md(name: str, description: str = "does something useful",
             body: str = "# T\n\nuse it\n", frontmatter: str | None = None) -> str:
    if frontmatter is None:
        frontmatter = f'name: "{name}"\ndescription: "{description}"\n'
    return f"---\n{frontmatter}---\n{body}"


def write_skill(root: Path, rel_path: str, text: str) -> Path:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_ok_tree(root: Path) -> Path:
    """A clean library: one shipped skill, nested metadata, live and http links."""
    skill = write_skill(
        root,
        ".agents/skills/alpha/SKILL.md",
        "---\n"
        'name: "alpha"\n'
        'version: 1.0.0\n'
        'description: "picks the skill the task needs"\n'
        "metadata:\n"
        "  requires:\n"
        '    bins: ["cargo"]\n'
        "  repos:\n"
        '    upstream: "https://example.invalid/up"\n'
        "---\n"
        "# Alpha\n\n"
        "see [the notes](notes.md) and [the site](https://example.invalid/).\n",
    )
    (skill.parent / "notes.md").write_text("notes\n", encoding="utf-8")
    return skill


class CheckSkills(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ok_tree_passes_and_lists(self):
        skill = write_ok_tree(self.root)
        proc = run(self.root, "--list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"{skill}\talpha", proc.stdout)
        self.assertIn("1 skill(s)", proc.stdout)
        self.assertEqual(proc.stderr, "")

    def test_yaml_cross_check_where_available(self):
        if yaml is None:
            print("note: PyYAML absent -- running the check's own assertions only")
            return
        text = write_ok_tree(self.root).read_text(encoding="utf-8")
        block = text.split("---\n")[1]
        spec = importlib.util.spec_from_file_location("check_skills", SCRIPT)
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        scalars, problems = guard.parse_frontmatter_scalars(block)
        self.assertEqual(problems, [])
        parsed = yaml.safe_load(block)
        self.assertEqual(scalars["name"], parsed["name"])
        self.assertEqual(scalars["description"], parsed["description"])
        self.assertEqual(scalars["version"], str(parsed["version"]))

    def test_no_frontmatter_fails(self):
        write_skill(self.root, ".agents/skills/alpha/SKILL.md", "# just a body\n")
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("NoFrontmatter", proc.stderr)

    def test_missing_name_fails(self):
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            "---\ndescription: \"no name here\"\n---\n# T\n",
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no non-empty `name`", proc.stderr)

    def test_oversize_frontmatter_reports_the_byte_budget(self):
        # The shape the rule exists for: a large block ahead of `name` pushes the
        # closing delimiter past the loader's 4096-byte budget, and the fields
        # behind the cut would drop silently.
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            "---\n"
            "metadata:\n"
            f"  blob: \"{'x' * 4200}\"\n"
            'name: "alpha"\n'
            'description: "picks"\n'
            "---\n# T\n",
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("still open", proc.stderr)
        self.assertIn("4096", proc.stderr)

    def test_long_name_fails_like_the_loader_fallback(self):
        write_skill(self.root, ".agents/skills/alpha/SKILL.md", skill_md("a" * 65))
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("not a slug", proc.stderr)
        self.assertIn("falls back", proc.stderr)

    def test_non_slug_name_fails(self):
        for bad in ("Alpha", "two--dashes", "-lead", "trail-", "under_score"):
            with tempfile.TemporaryDirectory() as other:
                write_skill(Path(other), f".agents/skills/{bad}/SKILL.md", skill_md(bad))
                proc = run(Path(other))
                self.assertEqual(proc.returncode, 1, bad)
                self.assertIn("not a slug", proc.stderr)

    def test_name_directory_mismatch_fails(self):
        write_skill(self.root, ".agents/skills/alpha/SKILL.md", skill_md("beta"))
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("does not match directory", proc.stderr)

    def test_missing_description_fails(self):
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            "---\nname: alpha\n---\n# T\n",
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no non-empty `description`", proc.stderr)

    def test_narrow_overlong_description_is_cut(self):
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            skill_md("alpha", description="y" * 1200),
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("cuts it to 1024 characters", proc.stderr)

    def test_wide_overlong_description_survives(self):
        # 400 CJK characters = 1200 UTF-8 bytes: over the byte cap, within the
        # character cap, so cap_string keeps it whole. The gate must agree.
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            skill_md("alpha", description="宽" * 400),
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_empty_body_fails(self):
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            "---\nname: alpha\ndescription: picks\n---\n",
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("body is empty", proc.stderr)

    def test_dangling_relative_link_fails(self):
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            skill_md("alpha", body="# T\n\nsee [gone](gone.md)\n"),
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("does not resolve", proc.stderr)
        self.assertIn("gone.md", proc.stderr)

    def test_anchor_only_and_http_links_are_ignored(self):
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            skill_md("alpha", body="# T\n\n[jump](#t) and [site](https://example.invalid/)\n"),
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_duplicate_name_across_roots_fails(self):
        write_skill(self.root, ".agents/skills/alpha/SKILL.md", skill_md("alpha"))
        write_skill(self.root, ".grok/skills/alpha/SKILL.md", skill_md("alpha"))
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("already defined by", proc.stderr)
        self.assertIn("first-seen", proc.stderr)
        self.assertIn(".grok", proc.stderr)

    def test_empty_library_fails(self):
        (self.root / ".agents/skills").mkdir(parents=True)
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no SKILL.md under any of", proc.stderr)

    def test_missing_shipped_library_fails(self):
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("shipped skills library is missing", proc.stderr)

    def test_skill_directly_in_scan_root_is_invisible(self):
        write_skill(self.root, ".agents/skills/SKILL.md", skill_md("skills"))
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("only inside subdirectories", proc.stderr)

    def test_deep_skill_beyond_walk_depth_fails(self):
        # deep/ sits at level 7; walk_for_skill_md stops at level 6.
        deep = ".agents/skills/" + "/".join(f"d{i}" for i in range(6)) + "/deep/SKILL.md"
        write_skill(self.root, deep, skill_md("deep"))
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("never sees it", proc.stderr)

    def test_skill_within_walk_depth_passes(self):
        write_skill(self.root, ".agents/skills/group/sub/deep/SKILL.md", skill_md("deep"))
        proc = run(self.root)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_malformed_frontmatter_line_fails(self):
        write_skill(
            self.root, ".agents/skills/alpha/SKILL.md",
            "---\nname: alpha\nnot a key line\ndescription: picks\n---\n# T\n",
        )
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("neither `key: value`", proc.stderr)

    def test_grok_root_alone_is_scanned(self):
        # .grok/skills content is repo content too; --list proves the walk reached
        # it even while the missing shipped library fails the run.
        write_skill(self.root, ".grok/skills/beta/SKILL.md", skill_md("beta"))
        proc = run(self.root, "--list")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("shipped skills library is missing", proc.stderr)
        self.assertIn(f"{self.root / '.grok/skills/beta/SKILL.md'}\tbeta", proc.stdout)

    def test_findings_carry_the_prefix(self):
        write_skill(self.root, ".agents/skills/alpha/SKILL.md", "no frontmatter\n")
        proc = run(self.root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("check-skills: ", proc.stderr)

    def test_unreadable_root_reports_usage_error(self):
        proc = run(self.root / "nope")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not a directory", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
