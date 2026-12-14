---
name: mac-installs
description: Read before installing any software on the owner's Mac, by a shell command, a Remote Control session or computer-use clicks: the source, checksum, signature and Gatekeeper checks, and what to report.
---

# Installing software on the owner's Mac: check it, then install

The owner does not want to be asked before Claude installs a tool on their Mac. They want every install checked for safety first, and to be able to see what was added. Project-local dependencies (uv, a virtual environment, `npm install` inside a repository) are free. Where the repository's `CLAUDE.md` or the project instructions differ, they win.

Before any install by any route (a shell command, a Remote Control session, or computer-use clicks: a download, a drag into Applications, the App Store, an installer window):

- **Official source only.** Homebrew's own core and cask taps, the Mac App Store, or the vendor's own site, docs or GitHub organization. Never a mirror, a re-upload, a look-alike name or a download link from an ad or a forum.
- **HTTPS, and the vendor's checksum or signature where one is published.** Compare it before installing.
- **Homebrew casks keep Gatekeeper.** A cask install keeps the quarantine flag, so macOS checks the app's notarization and scans it for malware at first launch; never pass `--no-quarantine`.
- **Signed and notarized.** For an `.app` or `.pkg` from outside Homebrew, run `python3 ~/.claude/skills/devkit/scripts/install_gate.py verify <path>` (code signature and Gatekeeper, which includes Apple's notarization and malware scan) and install only if it passes.
- **Never override macOS security.** Do not click "Open Anyway", remove the quarantine flag, turn off Gatekeeper or SIP, or approve a system extension or privacy permission the tool did not plainly need.
- **Stop when a check fails.** Do not install; tell the owner what failed and offer the official alternative if there is one.
- **Say what was added.** One line in the reply: what, from where, and why. Shell installs are also logged to `~/.claude/devkit-installs.log`.

On the Mac, the `install_gate.py` hook enforces the shell part: it refuses an unverified app or package, and refuses once a source that needs vetting (a web script piped into a shell, a third-party tap, a global pip, npm, cargo or gem install, `sudo`) so the checks above happen before the same command runs again. It refuses unpacking an archive straight into Applications, and always refuses turning off the quarantine flag, Gatekeeper or SIP. Computer-use installs, and routes the hook does not parse (a script downloaded and then run, `brew install` from a URL, opening a `.pkg` or `.dmg`), have no hook; this rule is the gate there.
