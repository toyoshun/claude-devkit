---
name: api-keys
description: Read before asking the owner to create, change, rotate or revoke an API key or secret, or before storing one: one key per purpose, least permission, a spend cap, where to store it, and one complete request.
---

# API keys and secrets: design first, then one request

The owner creates, copies and pastes every key. Never print, echo, log or read a key's value, and never ask the owner to paste a key into chat. A key handed over without a plan ends up shared, over-permitted, uncapped or in the wrong place, and the owner enters it all again. Where a repository's `CLAUDE.md` or the project instructions say otherwise, they win.

Before asking the owner to create or change a key:

- **One key per purpose and project.** A key used by two jobs hides which job spent the money and cannot be revoked for one of them. Example: an article writer and a video narrator each get their own key, unless one is about to leave that service.
- **A name that says what uses it**, the same in the provider's console and in the environment: `<project>-<purpose>`, such as `shop-writer`. Name the provider-side project after what it serves, not "Default project".
- **Least permission.** Restrict the key to the endpoints the code calls (for example only Responses: Write), and say which ones in the request.
- **A spend cap** on the key or its project, and prepaid credit with automatic top-up off where the provider allows it.
- **Stored where no command can print it.** In a cloud session's environment, use a network secret whenever the credential is a fixed HTTP header: it is added in transit and no command in the session can read it. Give the exact fields: host, header name, prefix, and value = the bare key. Exceptions: a credential that is not a single header (a service-account JSON file) and an Anthropic API key, which network secrets cannot hold, go in an environment variable; CI credentials go in GitHub Actions secrets; a GitHub Actions job that calls the Claude Messages API directly uses Workload Identity Federation instead where it can, so no key is stored, while `scripts/managed_agent_run.py` and the `agent-task` workflow still read a stored secret; on the Mac, use the keychain. A subscription login file (Codex's `auth.json`, a Claude login) never goes into a Claude cloud environment: Codex runs on the Mac and in Codex's own cloud. Say which case applies and why.
- **Review the design before asking.** Write the layout (provider project, key name, permissions, cap, where it is stored, which environment) in the repository's setup doc, check it against what already exists in the consoles and environments, and propose removing what it replaces (the owner OKs any revoke or delete).
- **Do your part, then one request.** In the owner's Chrome, open the provider's key page and the page that stores the key, and fill in all but the key. Check both just before you ask, but never read or capture a page once it may show a key. Without Chrome, or unattended, give every click and field. The day the key is in, check that its job works, without publishing.

When a key is no longer used, say so and revoke it (with the owner's OK); a revoked key cannot be restored, so check its last-used date first.
