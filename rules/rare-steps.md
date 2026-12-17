# Rare steps: read the skill first

Each of these comes up rarely and is costly to get wrong. The line here always holds; read the named devkit skill before doing the step.

- **Keys and secrets** (`api-keys` skill). Never print, echo, log or read a key's value, and never ask the owner to paste one into chat. The owner creates and pastes every key; revoke or delete one only with their OK.
- **An owner's approval that another session carries out** (`owner-approvals` skill). Pass it on as a record a tool checks, pinned to the exact version, never as the owner's words retold by another Claude. Where no such tool exists, the session that carries out the step asks the owner itself.
- **Installing software on the owner's Mac** (`mac-installs` skill), by any route. Check first instead of asking: official source over HTTPS, the vendor's checksum or signature where published, signed and notarized. Never override macOS security (no "Open Anyway", no quarantine removal, no Gatekeeper or SIP change); when a check fails, do not install and tell the owner what failed.
