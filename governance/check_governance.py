#!/usr/bin/env python3
"""Read-only consistency checker for APEX governance records.

Checks only; never writes, commits, or modifies the repository.
Exit codes: 0 = no FAIL, 1 = at least one FAIL, 2 = usage/error.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOV = ROOT / "governance"

REQUIRED = {
    "GOVERNANCE.md": ["## 1. Purpose", "## 2. Single source of truth", "## 5. Prohibitions"],
    "STATE.md": ["## 1. Snapshot", "## 6. Conflicting status claims"],
    "DECISIONS.md": ["## 1. Accepted decisions", "## 3. Open decisions"],
    "AUTHORIZATIONS.md": ["## 1. Active restrictions", "## 3. Open approval items"],
    "LEDGER.md": ["## 1. Work packages", "## 2. Event log"],
    "HANDOFF.md": ["## Current entry", "## Checker result"],
}

STATUSES = {
    "PROPOSED", "AUTHORIZED", "IMPLEMENTED", "TESTED", "VERIFIED",
    "COMMITTED", "PUBLISHED", "BLOCKED", "OPEN", "PENDING RUN",
    "PARTIAL", "SUPERSEDED", "MIGRATED",
}

results: list[tuple[str, str, str]] = []  # (status, check, detail)


def add(level: str, check: str, detail: str = "") -> None:
    results.append((level, check, detail))


def git(args: str) -> str:
    p = subprocess.run(["git", *args.split()], cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or f"git {' '.join(args)} failed")
    return p.stdout.strip()


def sha(s: str) -> str:
    return re.sub(r"[^0-9a-f]", "", s.lower())


def same(recorded: str, live: str) -> bool:
    """Match a full SHA or a unique unambiguous prefix."""
    r, l = sha(recorded), sha(live)
    if not r or not l:
        return False
    return l == r or l.startswith(r)


def main() -> int:
    try:
        branch = git("rev-parse --abbrev-ref HEAD")
        head = git("rev-parse HEAD")
        main_sha = git("rev-parse --verify main")
        origin_main = git("rev-parse --verify origin/main")
        ab = git("rev-list --left-right --count main...origin/main").split()
        ahead, behind = int(ab[0]), int(ab[1])
        status_lines = [l for l in git("status --porcelain").splitlines() if l.strip()]
        dirty_count = len(status_lines)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: cannot read live git state: {exc}")
        return 2

    # 1. Required files and headings
    for name, headings in REQUIRED.items():
        path = GOV / name
        if not path.exists():
            add("FAIL", f"missing {name}", "canonical record absent")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        missing = [h for h in headings if h not in text]
        if missing:
            add("FAIL", f"{name} headings", f"missing: {missing}")
        else:
            add("PASS", f"{name} present with required sections")

    state = (GOV / "STATE.md").read_text(encoding="utf-8", errors="replace") if (GOV / "STATE.md").exists() else ""

    # 2. STATE snapshot vs live git
    def snap(pattern: str) -> str:
        m = re.search(pattern, state, re.M | re.I)
        return m.group(1) if m else ""

    snap_branch = snap(r"\|\s*Branch \(checkout\)\s*\|\s*`([^`]+)`\s*\|")
    snap_head = snap(r"\|\s*HEAD\s*\|\s*`([0-9a-f]{40})`")
    snap_main = snap(r"\|\s*`main`\s*\|\s*`([0-9a-f]{40})`")
    snap_origin = snap(r"\|\s*`origin/main`\s*\|\s*`([0-9a-f]{7,40})`")
    snap_ab = snap(r"\|\s*`main` vs `origin/main`\s*\|\s*([0-9]/? ?ahead ?/ ?[0-9]+ behind)\s*\|")

    checks = [
        ("branch", snap_branch, branch),
        ("HEAD", snap_head, head),
        ("main", sha(snap_main), sha(main_sha)),
        ("origin/main", sha(snap_origin), sha(origin_main)),
    ]
    def governance_chain(recorded: str, live: str) -> int:
        """Commits recorded..live touching only governance/**, or -1 if any other file changed.

        A commit cannot contain its own hash, so STATE.md legitimately lags by the
        commit that carries it. Accept that lag only when every commit since the
        recorded tip touches the governance plane, so code/evidence drift is not
        hidden behind a self-referential snapshot.
        """
        if sha(recorded) == sha(live):
            return 0
        commits = [c for c in git(f"rev-list {recorded}..{live}").splitlines() if c]
        if not commits:
            return -1
        for commit in commits:
            files = [f for f in git(f"show --name-only --format= {commit}").splitlines() if f]
            if not files or not all(f.startswith("governance/") for f in files):
                return -1
        return len(commits)

    for label, recorded, live in checks:
        if not recorded:
            add("WARN", f"STATE snapshot {label}", "not found in snapshot table")
        elif sha(recorded) != sha(live):
            lag = governance_chain(recorded, live) if label == "HEAD" else -1
            if lag >= 0:
                add("PASS", f"STATE snapshot {label}",
                    f"{live[:12]} (governance self-reference lag, {lag} commit(s))")
            else:
                add("FAIL", f"STATE snapshot {label}",
                    f"recorded {recorded[:12]} != live {live[:12]}")
        else:
            add("PASS", f"STATE snapshot {label}", live[:12])

    if snap_ab:
        m = re.match(r"(\d+)\s*ahead\s*/\s*(\d+)\s*behind", snap_ab)
        if m is None:
            add("WARN", "STATE ahead/behind", f"unparseable snapshot row: {snap_ab!r}")
        elif (int(m.group(1)), int(m.group(2))) != (ahead, behind):
            lag = governance_chain(snap_head, head)
            if lag >= 0 and (ahead, behind) == (int(m.group(1)) + lag, int(m.group(2))):
                add("PASS", "STATE ahead/behind",
                    f"{ahead}/{behind} (+{lag} governance-only commit(s) since snapshot)")
            else:
                add("FAIL", "STATE ahead/behind", f"recorded {m.groups()} != live {(ahead, behind)}")
        else:
            add("PASS", "STATE ahead/behind", f"{ahead}/{behind}")
    else:
        add("WARN", "STATE ahead/behind", "not found in snapshot table")

    # 3. Authorization and hold presence
    auth = (GOV / "AUTHORIZATIONS.md").read_text(encoding="utf-8", errors="replace") if (GOV / "AUTHORIZATIONS.md").exists() else ""
    if "§182" in auth and "ACTIVE" in auth:
        add("PASS", "AUTHORIZATIONS records §182 ACTIVE")
    else:
        add("FAIL", "AUTHORIZATIONS hold state", "§182 not recorded ACTIVE")
    if "Not authorized" in auth or "not authorized" in auth.lower():
        add("PASS", "AUTHORIZATIONS states non-authorized scope")
    else:
        add("WARN", "AUTHORIZATIONS non-authorized scope", "explicit exclusion not found")

    # 4. Decisions: A6 must remain open, not decided
    dec = (GOV / "DECISIONS.md").read_text(encoding="utf-8", errors="replace") if (GOV / "DECISIONS.md").exists() else ""
    if "OPEN — no selection" in dec and "A6" in dec:
        add("PASS", "A6 remains OPEN (no manufactured decision)")
    else:
        add("FAIL", "A6 decision state", "expected 'OPEN — no selection' for A6")

    # 5. Ledger integrity
    ledger_path = GOV / "LEDGER.md"
    if ledger_path.exists():
        ledger = ledger_path.read_text(encoding="utf-8", errors="replace")
        event_rows = [
            l for l in ledger.splitlines()
            if re.match(r"^\|\s*E-\d{3,4}\s*\|", l)
        ]
        ids = [re.match(r"^\|\s*(E-\d{3,4})\s*\|", l).group(1) for l in event_rows]
        if len(ids) != len(set(ids)):
            add("FAIL", "LEDGER event IDs", "duplicate IDs")
        else:
            add("PASS", f"LEDGER event IDs unique ({len(ids)})", ", ".join(ids))
        bad_status = []
        for l in event_rows:
            cells = [c.strip() for c in l.strip("|").split("|")]
            if len(cells) >= 6 and cells[5] not in STATUSES:
                bad_status.append((cells[0], cells[5]))
        if bad_status:
            add("WARN", "LEDGER status vocabulary", f"non-standard: {bad_status}")
        else:
            add("PASS", "LEDGER status vocabulary", f"{len(event_rows)} rows")
        if not event_rows:
            add("FAIL", "LEDGER event log", "no E-* rows found")
        if any("PENDING RUN" in l for l in event_rows):
            add("WARN", "LEDGER pending run", "a row is PENDING RUN; append the result row when done")
    else:
        add("FAIL", "LEDGER.md missing", "")

    # 6. Legacy status claims (retained originals -> WARN, not FAIL)
    legacy_checks = [
        ("PROJECT_STATE.md", r"HEAD:\s*`([0-9a-f]{7,40})`", "project state HEAD claim"),
        ("docs/CURRENT_STATUS_20261223.md", r"\*\*Main:\*\*\s*`([0-9a-f]{7,40})`", "status main claim"),
        ("docs/DEVELOPMENT_LEDGER.md", r"main tip\s*`([0-9a-f]{7,40})`", "ledger main-tip claim"),
    ]
    legacy_hits = 0
    for rel, pattern, label in legacy_checks:
        p = ROOT / rel
        if not p.exists():
            continue
        m = re.search(pattern, p.read_text(encoding="utf-8", errors="replace"))
        if not m:
            continue
        legacy_hits += 1
        claimed = sha(m.group(1))
        if claimed not in {sha(head), sha(main_sha), sha(origin_main)}:
            add("WARN", f"legacy {label}", f"{rel} pins {m.group(1)[:12]}, not current")
        else:
            add("PASS", f"legacy {label}", f"{rel} matches current {m.group(1)[:12]}")
    if legacy_hits == 0:
        add("INFO", "legacy scan", "no targeted legacy claims found")

    # 7. Handoff authorization boundary
    hand = (GOV / "HANDOFF.md").read_text(encoding="utf-8", errors="replace") if (GOV / "HANDOFF.md").exists() else ""
    if "Phase 5" in hand and "separate approval" in hand.lower():
        add("PASS", "HANDOFF states Phase 5 boundary")
    else:
        add("WARN", "HANDOFF Phase 5 boundary", "explicit boundary not found")

    width = max(len(c) for _, c, _ in results)
    for level, check, detail in results:
        print(f"[{level:4}] {check.ljust(width)}  {detail}")
    fails = sum(1 for l, _, _ in results if l == "FAIL")
    warns = sum(1 for l, _, _ in results if l == "WARN")
    print(f"\nSUMMARY: {len(results)} checks, {fails} FAIL, {warns} WARN")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())