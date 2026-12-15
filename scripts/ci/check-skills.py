#!/usr/bin/env python3
"""Refuse a shipped skill the engine would silently mangle or never find.

`.agents/skills/` is this fork's factory engineering library (four skills as of
2026-12-15: upstream sync, verify gates, release checklist, TUI verification). The
loader in `xai-grok-tools/src/implementations/skills/discovery.rs` is deliberately
forgiving, because it also reads third-party and user content. Every one of those
forgiving paths is a silent failure when it fires on a *shipped* skill:

- `read_frontmatter_only` stops reading at 4096 bytes counted from the top of the
  file, opening and closing `---` lines included. Frontmatter past the cut is simply
  absent, so a `name:` that sits behind a large `metadata:` block falls back to the
  directory name and nothing says so.
- An invalid frontmatter `name` (over 64 bytes, a `--`, a capital letter) is replaced
  by the directory name, so the skill list and the filesystem stop agreeing.
- `cap_string(description, 1024)` cuts a long description at load: when it is over
  1024 bytes *and* over 1024 characters, what the model picks the skill by is a
  prefix of what the author wrote.
- Dedupe is first-seen-wins (`.chaos` > `.grok` > `.agents`, lexicographic within a
  root), so the second skill with the same name never surfaces anywhere.
- `walk_for_skill_md` reads a `SKILL.md` only inside subdirectories, and only up to
  six levels below a scan root. Deeper than that, the skill is never discovered and
  still reads as live content on disk.

What is enforced, per SKILL.md found under a scan root:

1. It lives in a subdirectory of a scan root (`.chaos/skills`, `.grok/skills`,
   `.agents/skills`, in the engine's discovery order), no more than six levels down.
   A `SKILL.md` sitting directly in a scan root is invisible to the engine and fails.
2. Frontmatter starts with `---`, closes with a `---` line, and the bytes from the
   top of the file through the closing delimiter stay within 4096.
3. Top-level frontmatter scalars parse; `name` and `description` are present.
4. `name` is a valid slug the engine would keep (`[a-z0-9-]`, no leading/trailing
   hyphen, no `--`, at most 64 bytes) and equals its directory name, so the list and
   the tree cannot disagree.
5. `description` is non-empty and survives the 1024 cap uncut.
6. The body after frontmatter is non-empty.
7. Relative Markdown links resolve from the skill's own directory; `http(s)://` and
   anchor-only links are left alone.
8. No two skills in this repository share a `name`.
9. `.agents/skills` exists and holds at least one skill: this gate exists because the
   library does, and an empty scan is the contract breaking, not a clean tree.

Not covered, stated rather than pretended: the body token cap (the loader truncates
large bodies at read, a size problem rather than a correctness one); user-scope
`~/.chaos/skills`; the `.claude`/`.cursor` vendor trees, purged in this fork; and
absolute URLs, which are not claims about this repository.

Usage:
    check-skills.py [--root DIR] [--list]
Exit: 0 = every skill parses, matches its directory, fits its caps, resolves its
      links and is uniquely named; 1 = findings; 2 = the tree could not be read.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve()
REPO = SCRIPT.parents[2]

# The engine's project-scope scan roots, in discovery order: `.chaos` first because
# dedupe downstream keeps the first-seen skill of a name.
SCAN_ROOTS = (".chaos/skills", ".grok/skills", ".agents/skills")
SHIPPED_ROOT = ".agents/skills"
MAX_FRONTMATTER_BYTES = 4096
MAX_NAME_LEN = 64
MAX_DESCRIPTION_LEN = 1024
# walk_for_skill_md collects a SKILL.md from subdirectories at levels 1..6 below the
# scan root; level 7 is never reached.
MAX_WALK_LEVELS = 6
# Report-level-only bound for deeper finds: an arbitrarily deep tree must not hang the walk.
REPORT_DEPTH_LIMIT = 20

NAME_KEY = "name"
DESCRIPTION_KEY = "description"
SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
FRONT_KEY_RE = re.compile(r"^([A-Za-z0-9_-]+):(?:\s+(.*))?$")
LINK_RE = re.compile(r"(?<!\!)\[[^\]]*\]\(\s*([^)\s]+?)\s*\)")
ANCHOR_RE = re.compile(r"#.*$")
BLOCK_SCALAR_MARKERS = (">", ">-", ">+", "|", "|-", "|+")


def find_skills(scan_root: Path) -> tuple[list[Path], list[str]]:
    """Mirror walk_for_skill_md: subdirectories only, lexicographic, level-capped.

    Returns the discovered SKILL.md paths plus findings for the ones the engine would
    never reach.
    """
    skills: list[Path] = []
    findings: list[str] = []

    if (scan_root / "SKILL.md").is_file():
        findings.append(
            f"{scan_root / 'SKILL.md'}: sits directly in the scan root; "
            f"the engine reads SKILL.md only inside subdirectories"
        )

    def walk(directory: Path, level: int) -> None:
        if level > REPORT_DEPTH_LIMIT or not directory.is_dir():
            return
        for child in sorted(directory.iterdir(), key=lambda p: p.name):
            if not child.is_dir():
                continue
            skill_md = child / "SKILL.md"
            if skill_md.is_file():
                if level > MAX_WALK_LEVELS:
                    findings.append(
                        f"{skill_md}: {level} levels below the scan root; "
                        f"the engine walks at most {MAX_WALK_LEVELS} and never sees it"
                    )
                else:
                    skills.append(skill_md)
            walk(child, level + 1)

    if scan_root.is_dir():
        walk(scan_root, 1)
    return skills, findings


def split_frontmatter(text: str) -> tuple[str | None, int, bool]:
    """Return (frontmatter block or None, bytes read, an opening `---` was seen).

    Mirrors the engine: leading blank lines are allowed, the opening line must be
    `---`, the block closes at the first `\n---`, and the byte count that the
    4096 cap sees includes both delimiter lines. A frontmatter still open when
    the byte budget is spent reads as None, exactly as the loader stops mid-file.
    """
    consumed = 0
    seen_opening = False
    lines = text.splitlines(keepends=True)
    block: list[str] = []
    for line in lines:
        consumed += len(line.encode("utf-8"))
        if consumed > MAX_FRONTMATTER_BYTES:
            break
        stripped = line.strip()
        if not seen_opening:
            if stripped == "---":
                seen_opening = True
                block.append(line)
            elif stripped:
                break
        else:
            block.append(line)
            if stripped == "---":
                return "".join(block), consumed, seen_opening
    return None, consumed, seen_opening


def parse_frontmatter_scalars(block: str) -> tuple[dict[str, str], list[str]]:
    """Top-level scalar strings, in the shape the loader's recovery accepts.

    Nested mappings, list items and block scalars are tolerated so the shipped
    `metadata:` blocks parse; only a top-level line that is neither `key: value`
    nor part of a nested block is a finding.
    """
    scalars: dict[str, str] = {}
    problems: list[str] = []
    lines = block.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.strip() == "---":
            i += 1
            continue
        if line[0] in " \t" or line.lstrip().startswith("- "):
            i += 1
            continue
        match = FRONT_KEY_RE.match(line)
        if match is None:
            problems.append(
                f"frontmatter line is neither `key: value` nor indented content: {line.strip()!r}"
            )
            i += 1
            continue
        key, value = match.group(1), (match.group(2) or "").strip()
        if value in BLOCK_SCALAR_MARKERS:
            j = i + 1
            gathered: list[str] = []
            while j < len(lines) and (not lines[j].strip() or lines[j][0] in " \t"):
                if lines[j].strip():
                    gathered.append(lines[j].strip())
                j += 1
            joiner = " " if value.startswith(">") else "\n"
            scalars[key] = joiner.join(gathered).strip()
            i = j
            continue
        if value == "":
            j = i + 1
            while j < len(lines) and (
                not lines[j].strip()
                or lines[j][0] in " \t"
                or lines[j].lstrip().startswith("- ")
            ):
                j += 1
            scalars[key] = "" if j == i + 1 else scalars.get(key, "")
            i = j
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        scalars[key] = value
        i += 1
    return scalars, problems


def is_valid_skill_name(name: str) -> bool:
    return (
        bool(name)
        and len(name) <= MAX_NAME_LEN
        and SLUG_RE.fullmatch(name) is not None
    )


def description_is_truncated(description: str) -> bool:
    """The loader cuts when the text is over 1024 bytes, keeping 1024 characters.

    Bytes over the cap with characters within it (CJK-heavy text) survive whole, so
    only text that is over both counts is actually shown shorter than written.
    """
    return (
        len(description.encode("utf-8")) > MAX_DESCRIPTION_LEN
        and len(description) > MAX_DESCRIPTION_LEN
    )


def check_links(skill_md: Path, body: str) -> list[str]:
    findings: list[str] = []
    for match in LINK_RE.finditer(body):
        target = match.group(1)
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        target = ANCHOR_RE.sub("", target).strip()
        if not target or "://" in target or target.startswith("mailto:"):
            continue
        if re.match(r"^[A-Za-z]:[/\\]", target) or target.startswith("/"):
            continue
        if not (skill_md.parent / target).exists():
            findings.append(
                f"{skill_md}: link target {match.group(1)!r} does not resolve from {skill_md.parent}"
            )
    return findings


def check_skill(skill_md: Path) -> tuple[str | None, list[str]]:
    """Validate one SKILL.md; return its declared name and the findings."""
    findings: list[str] = []
    text = skill_md.read_text(encoding="utf-8")
    block, frontmatter_bytes, seen_opening = split_frontmatter(text)
    if block is None:
        if seen_opening:
            findings.append(
                f"{skill_md}: frontmatter is still open {frontmatter_bytes} bytes in; "
                f"the loader stops reading at {MAX_FRONTMATTER_BYTES} and never sees "
                f"the rest, so later fields drop silently"
            )
        else:
            findings.append(
                f"{skill_md}: no `---`-delimited frontmatter; the loader reports NoFrontmatter"
            )
        return None, findings
    # A block the engine accepted is by construction within the 4096-byte budget:
    # read_frontmatter_only returns only when the closing `---` was read inside it.
    # The block is a verbatim prefix of the text, but possibly after leading blank
    # lines the engine tolerates, so split on the block itself.
    body = text.split(block, 1)[1]
    if not body.strip():
        findings.append(f"{skill_md}: body is empty; the skill loads as nothing")

    scalars, problems = parse_frontmatter_scalars(block)
    findings.extend(f"{skill_md}: {problem}" for problem in problems)

    name = scalars.get(NAME_KEY)
    if not name:
        findings.append(f"{skill_md}: frontmatter has no non-empty `name`")
    elif not is_valid_skill_name(name):
        findings.append(
            f"{skill_md}: name {name!r} is not a slug of at most {MAX_NAME_LEN} bytes "
            f"in [a-z0-9-]; the loader silently falls back to the directory name"
        )
    elif name != skill_md.parent.name:
        findings.append(
            f"{skill_md}: name {name!r} does not match directory "
            f"{skill_md.parent.name!r}; the list and the tree disagree"
        )

    description = scalars.get(DESCRIPTION_KEY)
    if not description:
        findings.append(
            f"{skill_md}: frontmatter has no non-empty `description`; the loader "
            f"would derive one from the body and the author loses control of it"
        )
    elif description_is_truncated(description):
        shown = len(description.encode("utf-8"))
        findings.append(
            f"{skill_md}: description is {shown} bytes; the loader cuts it to "
            f"{MAX_DESCRIPTION_LEN} characters and the skill list shows a prefix"
        )

    if body.strip():
        findings.extend(check_links(skill_md, body))
    return name, findings


def scan(root: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    """Every skill under every scan root plus the findings across all rules."""
    found: list[tuple[str, Path]] = []
    findings: list[str] = []

    shipped_root = root / SHIPPED_ROOT
    if not shipped_root.is_dir():
        findings.append(f"{shipped_root}: the shipped skills library is missing")

    for rel in SCAN_ROOTS:
        skills, walk_findings = find_skills(root / rel)
        findings.extend(walk_findings)
        for skill_md in skills:
            name, skill_findings = check_skill(skill_md)
            findings.extend(skill_findings)
            if name:
                found.append((name, skill_md))

    # First-seen-wins, in the engine's order; later duplicates are dead weight.
    seen: dict[str, Path] = {}
    for name, skill_md in found:
        first = seen.get(name)
        if first is not None:
            findings.append(
                f"{skill_md}: name {name!r} is already defined by {first}; "
                f"discovery keeps the first-seen and this one never surfaces"
            )
        else:
            seen[name] = skill_md

    if not found and not findings:
        findings.append(
            "no SKILL.md under any of "
            + ", ".join(SCAN_ROOTS)
            + "; an empty scan is the contract breaking, not a clean tree"
        )
    return found, findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO, help="repository root")
    parser.add_argument("--list", action="store_true", help="print every skill found")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    if not root.is_dir():
        print(f"check-skills: repository root {root} is not a directory", file=sys.stderr)
        return 2

    try:
        found, findings = scan(root)
    except OSError as err:
        print(f"check-skills: {err}", file=sys.stderr)
        return 2

    if args.list:
        for name, skill_md in found:
            print(f"{skill_md}\t{name}")

    if findings:
        for finding in findings:
            print(f"check-skills: {finding}", file=sys.stderr)
        print(
            f"check-skills: {len(found)} skill(s) scanned, {len(findings)} finding(s)",
            file=sys.stderr,
        )
        return 1

    print(f"check-skills: {len(found)} skill(s), all parse, match their directories and resolve")
    return 0


if __name__ == "__main__":
    sys.exit(main())
