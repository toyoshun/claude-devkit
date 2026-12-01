#!/usr/bin/env bash
# Usage: bash install.sh [--copy]. Safe to rerun.

here="$(cd "$(dirname "$0")" && pwd -P)"
dest="$HOME/.claude/skills/devkit"
mode=link
[ "${1:-}" = "--copy" ] && mode=copy

bash "$here/scripts/install_pstack.sh" 3

mkdir -p "$HOME/.claude/skills"
if [ -d "$dest" ] && [ "$(cd "$dest" && pwd -P)" = "$here" ] && [ ! -L "$dest" ]; then
  echo "devkit: $dest is this checkout, left as is"
else
  rm -rf "$dest"
  if [ "$mode" = copy ]; then
    cp -R "$here" "$dest" && echo "devkit: copied to $dest"
  else
    ln -sfn "$here" "$dest" && echo "devkit: linked $dest -> $here"
  fi
fi

DEVKIT_NO_BG_INSTALL=1 bash "$here/scripts/bootstrap.sh"
echo "bootstrap: done"
exit 0
