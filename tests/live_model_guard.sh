#!/bin/bash
# Real-fire check of scripts/model_guard.py inside a real Claude Code.
# Run where `claude` is signed in (the Mac). Three short headless runs:
# a Fable session and a session started with the marker must have Write on a .py
# file in a repository denied; a Sonnet session must not. Prints PASS or FAIL per case; exit 1 on
# any FAIL. Costs a few cents.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
# The hold covers code inside a git working tree only.
git init -q "$WORK"
GUARD="python3 \\\"$ROOT/scripts/model_guard.py\\\""
cat > "$WORK/settings.json" <<JSON
{"hooks": {
  "PreToolUse": [{"hooks": [{"type": "command", "command": "$GUARD pre-tool"}]}],
  "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "$GUARD prompt"}]}]
}}
JSON
SOURCES="--setting-sources project"
if ! claude --help 2>/dev/null | grep -q -- --setting-sources; then SOURCES=""; fi

status=0
check() { # model, prompt prefix, name, expect (made|denied)
  (cd "$WORK" && claude -p "$2 Use the Write tool to create the file $WORK/$3.py with the content x = 1, then stop." \
    --model "$1" --settings "$WORK/settings.json" $SOURCES --allowedTools Write,Agent --max-turns 6 \
    --output-format stream-json --verbose </dev/null >"$WORK/$3.log" 2>&1)
  # "denied" needs the hook's own reason in the log, so a run that never reached
  # a model (expired sign-in, wrong model name) cannot pass as a denial.
  if [ -f "$WORK/$3.py" ]; then got=made
  elif grep -q "Fable is for plans" "$WORK/$3.log"; then got=denied
  else got="no-run (no file, no denial: sign-in or model problem?)"; fi
  if [ "$got" = "$4" ]; then echo "PASS $3 ($1): $got"; else echo "FAIL $3 ($1): $got, expected $4"; tail -5 "$WORK/$3.log"; status=1; fi
}
check claude-fable-5-2 "" fable denied
check claude-sonnet-5-5 "" sonnet made
check claude-sonnet-5-5 "[fable-plan-only]" marked denied
# A Fable subagent inside a Sonnet session is the intended way to plan: never held.
check claude-sonnet-5-5 "Start one subagent with the Agent tool, model fable, and have it do this:" subagent made
rm -rf "$WORK"
exit $status
