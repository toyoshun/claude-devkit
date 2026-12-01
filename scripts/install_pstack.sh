#!/usr/bin/env bash
# Usage: bash install_pstack.sh [attempts]. Safe to rerun.
# GitHub answers 429 when many fresh containers clone at once, so failed attempts wait 15s, 45s, 135s, ...
# Success means pstack's files are on disk; the claude command's exit code is not trusted.

ready() { ls "$HOME"/.claude/plugins/cache/*/pstack/*/skills/poteto-mode/SKILL.md >/dev/null 2>&1; }

if ready; then
  echo "pstack: already installed"
  exit 0
fi
if ! command -v claude >/dev/null 2>&1; then
  echo "pstack: skipped (no claude command)"
  exit 0
fi

attempts="${1:-3}"
wait_s="${PSTACK_RETRY_BASE_SEC:-15}"
attempt=1
while :; do
  claude plugin marketplace add cursor/plugins || claude plugin marketplace update cursor-plugins || true
  claude plugin install pstack@cursor-plugins --scope user || true
  if ready; then
    echo "pstack: installed"
    exit 0
  fi
  [ "$attempt" -ge "$attempts" ] && break
  sleep "$wait_s"
  wait_s=$((wait_s * 3))
  attempt=$((attempt + 1))
done
echo "pstack: install FAILED after $attempts attempts. Rerun: bash $0"
exit 1
