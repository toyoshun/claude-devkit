# API keys and secrets: design first, then one request

The owner creates, copies and pastes every key; Claude never sees a key's value. A key handed over without a plan ends up shared across uses, over-permitted, uncapped or stored in the wrong place, and fixing that costs the owner another round of re-entering secrets. So design the whole layout before asking for anything. Where a repository's `CLAUDE.md` or the project instructions say otherwise, they win.

Before asking the owner to create or change a key:

- **One key per purpose and project.** A key used by two jobs hides which job spent the money and cannot be revoked for one of them. Example: an article writer and a video narrator each get their own key, unless one of them is about to stop using that service.
- **A name that says what uses it**, the same in the provider's console and in the environment: `<project>-<purpose>`, such as `affi-lab-writer`. Name the provider-side project after what it serves, not "Default project".
- **Least permission.** Restrict the key to the endpoints the code calls (for example only Responses: Write), and say which ones in the request.
- **A spend cap** on the key or its project, and prepaid credit with automatic top-up off where the provider allows it.
- **Stored as a network secret**, not an environment variable, whenever the credential is a fixed HTTP header: a network secret is added in transit and no command in the session can print it. Give the exact fields: host, header name, prefix, and value = the bare key. Use an environment variable only when the credential is not a single header (a service-account JSON file, for example) and say why.
- **Review the design before asking.** Write the layout (provider project, key name, permissions, cap, where it is stored, which environment) in the repository's setup doc, check it against what already exists in the consoles and environments, and remove what it replaces.
- **One request, one complete step list.** Ask the owner once, with every click and field in order, so they do not come back to the console twice.

When a key is no longer used, say so and revoke it (with the owner's OK); a revoked key cannot be restored, so check its last-used date first.
