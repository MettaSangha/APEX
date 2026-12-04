#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "=== APEX BASELINE AUDIT ==="
echo "utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "repo_file_count: $(find . -type f -not -path './.git/*' -not -path './.venv/*' -not -path '*/__pycache__/*' -not -path './.pytest_cache/*' | wc -l | tr -d ' ')"
echo "inside_git_work_tree: $(git rev-parse --is-inside-work-tree)"
echo "python: $(python3 --version 2>&1)"
echo "pytest: $(python3 -m pytest --version 2>&1)"
echo "=== requirements.txt ==="
cat requirements.txt
echo "=== git status (pre-first-commit) ==="
git status --porcelain
