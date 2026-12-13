# pstack and Codex

In pstack's parallel phases (arena, interrogate, swarm), give one seat (the `inherit-parent` seat) to Codex.

- Reach Codex through the `codex:codex-rescue` subagent. Never call Codex directly from poteto-mode.
- When Codex is unavailable (the call fails or its login expired), give the seat back to Claude and continue.
- This rule covers only the pstack seat that uses the local `codex` command, available only on the Mac. Codex cloud tasks need neither the command nor this file.
