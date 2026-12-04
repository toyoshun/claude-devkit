# Keep threads and runs short

Every model call re-reads the whole conversation from the cache, so a tool call late in a long thread costs several times one early on. These re-reads are most of the token use, so the length of a thread matters more than the size of any one answer.

- One task per thread. A project coordinator starts a new thread for each new task and never routes a new task into an existing thread. When the task is done (its PRs merged, its deliverable accepted), resolve and stop. A different task goes to a new thread; in a project, ask the coordinator for one.
- Hand off instead of growing. After the third merged PR in one thread, or when the context-budget note appears, finish the step in progress and merge any open PR first (`pr-flow.md`), save lasting facts to memory, and write a handoff of at most 15 lines: goal, what is done, a blocked PR if one could not merge, next step, decisions and why. Continue in a fresh thread: in a project thread, send it with `message_coordinator` asking for a new thread, then resolve this one.
- Keep tool output small, because it stays in context for every later call. Ask for only the fields you need (`gh api --jq`, `head`, `tail`, `grep`), read only the failing part of a CI log, read files by range, and give reads of large or many files to a subagent that returns the conclusion.
- Make fewer calls: combine shell commands, and send independent calls together.
- A scheduled run starts in a fresh session each time and follows only its runbook. When there is nothing to do, it ends within three tool calls and reads no skill, playbook or file beyond what its runbook needs. Never point a schedule at an existing thread.
- The repository's `CLAUDE.md` and the project instructions win where they differ.
