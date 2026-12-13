# Claude in Chrome: leave no tab groups behind

The owner's own Chrome (Claude in Chrome, `mcp__claude-in-chrome__*`) is shared with the owner's work. Every session gets its own tab group, and no session can see, reuse or close another session's group, even a group from an earlier turn of the same conversation (`tabs_context_mcp` says so). A new group per session, and per turn after a restart, cannot be avoided; the fix is to leave none behind. Where the repository's `CLAUDE.md` or the project instructions differ, they win.

- Use the owner's Chrome only for a step that needs it (their sign-ins, their real browser). Do not open a group for reading a public page that `WebFetch` or search can read.
- Call `tabs_context_mcp` without `createIfEmpty` first. Create the group (`createIfEmpty: true`) only right before the first browser action. It opens a window with an empty tab: use that tab for the first page instead of calling `tabs_create_mcp`.
- Open as few tabs as the step needs, and reuse your own tab for the next page instead of opening another.
- Close every tab you created with `tabs_close_mcp` before you end the turn, not only at the end of the task. Closing the group's last tab makes Chrome remove the group. A later turn opens a new group and closes it the same way.
- Keep a tab open only when the owner must act in it (a sign-in, a review). Say so in the reply, and tell them to close it when done, since no later session can.
- Never close or regroup tabs outside your own group, never switch to the built-in app browser to avoid groups, and never ask the owner to stop using their real Chrome.
