#!/usr/bin/env bash

(
  root="$(cd "$(dirname "$0")/.." && pwd)"
  claude_dir="$HOME/.claude"

  stamp="$claude_dir/devkit-sync.stamp"
  interval="${DEVKIT_SYNC_INTERVAL_MIN:-180}"
  if [ -d "$root/.git" ] && [ -z "$(find "$stamp" -mmin -"$interval" 2>/dev/null)" ] \
    && [ "$(git -C "$root" symbolic-ref --short -q HEAD)" = main ] \
    && [ -z "$(git -C "$root" status --porcelain --untracked-files=no)" ]; then
    mkdir -p "$claude_dir" && touch "$stamp"
    GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=5" \
      git -C "$root" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=10 pull -q --ff-only || true
  fi

  lock="$claude_dir/pstack-install.lock"
  if [ -z "${DEVKIT_NO_BG_INSTALL:-}" ] && ! ls "$HOME"/.claude/plugins/cache/*/pstack/*/skills/poteto-mode/SKILL.md >/dev/null 2>&1 \
    && command -v claude >/dev/null 2>&1 && [ -f "$root/scripts/install_pstack.sh" ] \
    && [ -z "$(find "$lock" -mmin -30 2>/dev/null)" ]; then
    mkdir -p "$claude_dir" && touch "$lock"
    nohup bash -c 'bash "$1/scripts/install_pstack.sh" 5 && bash "$1/scripts/bootstrap.sh"' _ "$root" \
      >"$claude_dir/pstack-install.log" 2>&1 </dev/null &
  fi

  (
    src=$(ls -d "$HOME"/.claude/plugins/cache/*/pstack/*/skills/poteto-mode 2>/dev/null | sort -V | tail -n1)
    [ -f "$src/SKILL.md" ] || exit 0
    dst="$HOME/.claude/skills/poteto-mode-auto"
    rm -rf "$dst" && mkdir -p "$dst" && cp -R "$src/." "$dst/" || exit 0
    awk -v src="$src" '
      NR<=12 && /^disable-model-invocation:/ {next}
      /^name: poteto-mode$/ {print "name: poteto-mode-auto"; next}
      {print}
      /^---$/ && ++n==2 {print "\n> Model-invocable copy. Resolve relative paths in this file from `" src "/`."}
    ' "$src/SKILL.md" > "$dst/SKILL.md"
  ) || true

  hooks_root="$root"
  [ "$(cd "$HOME/.claude/skills/devkit" 2>/dev/null && pwd -P)" = "$(cd "$root" && pwd -P)" ] && hooks_root="$HOME/.claude/skills/devkit"
  python3 "$root/scripts/settings_hooks.py" "$hooks_root" || true

  # A copy still equal to an earlier devkit default (cksum) gets the new default; an edited one is kept.
  models="$claude_dir/rules/pstack-models.md"
  if [ -f "$root/rules/pstack-models.md" ]; then
    if [ ! -e "$models" ] || [ "$(cksum < "$models")" = "3306456099 644" ]; then
      mkdir -p "$claude_dir/rules" && cp "$root/rules/pstack-models.md" "$models"
    fi
  fi

  for rule in pstack-principles.md pr-flow.md thread-budget.md usage-ladder.md rare-steps.md chrome-tabs.md; do
    if [ -f "$root/rules/$rule" ]; then
      mkdir -p "$claude_dir/rules" && cp "$root/rules/$rule" "$claude_dir/rules/$rule"
    fi
  done

  # Rules that became skills; a copy left in ~/.claude/rules would still load in every session.
  for rule in api-keys.md owner-approvals.md mac-installs.md; do
    rm -f "$claude_dir/rules/$rule"
  done

  cleanup_root="${DEVKIT_CLEANUP_ROOT:-$HOME/dev}"
  cleanup_stamp="$claude_dir/devkit-cleanup.stamp"
  if [ -d "$cleanup_root" ] && [ -z "$(find "$cleanup_stamp" -mmin -1440 2>/dev/null)" ]; then
    mkdir -p "$claude_dir" && touch "$cleanup_stamp"
    nohup python3 "$root/scripts/cleanup.py" local --root "$cleanup_root" --apply \
      >"$claude_dir/devkit-cleanup.log" 2>&1 </dev/null &
  fi

  if command -v codex >/dev/null 2>&1 && [ ! -e "$claude_dir/rules/pstack-codex.md" ] && [ -f "$root/rules/pstack-codex.md" ]; then
    mkdir -p "$claude_dir/rules" && cp "$root/rules/pstack-codex.md" "$claude_dir/rules/pstack-codex.md"
  fi
) >/dev/null 2>&1 || true
exit 0
