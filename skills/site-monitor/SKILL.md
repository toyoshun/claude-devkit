---
name: site-monitor
description: Watch a published website after launch - an outside 5-minute uptime pinger, health checks a few times a day, daily link and TLS/domain expiry checks, a daily self-test of the checks, a weekly summary, and visit counts that keep people apart from robots - and respond by fixing first and reporting what was done. Use when setting up monitoring for a site, or when a scheduled monitoring run fires.
---

# Site monitor

The repository's `CLAUDE.md` and the project instructions win where they differ.

A site that is live needs someone to notice when it breaks. `scripts/site_monitor.py` in this plugin checks the public site from outside, with no keys and no install, and the steps below turn its output into action.

## Set up (once per site)

1. Add `site_monitor` to the repository's `.claude/devkit.json`. The script's docstring lists the keys. Put affiliate or tracking hosts in `skip_hosts`, and the site's own redirect links (for example `/go/`) in `no_follow_prefixes`, so a check never counts as a click. If the repository knows which posts should be public by now (scheduled posts), give a command in `expect_cmd` that prints their slugs. A repository that runs several sites keeps each site's object elsewhere and passes it with `--config FILE` (one run per site).
2. Run `health`, `links` and `expiry` once and read the output. Fix what fails before scheduling.
3. Without GitHub Actions, pass `--log` with a file in a place that outlives a session, such as a project's shared files folder.
4. Schedule the checks, after the owner agreed to monitoring. Split the watching by how fast someone must know and who can fix it. "The site is down" needs minutes, and usually only the host can fix it; broken links, scheduled posts and expiry dates can wait hours, and Claude can fix most of them. Do not run every check hourly to get the first: GitHub drops most hourly scheduled runs, and patching that adds parts the owner must keep alive.
   - **Down: an outside uptime pinger.** A free 5-minute keyword monitor (for example UptimeRobot's free plan, which allows commercial sites) opens the home page and alerts the owner's phone app when it does not answer or loses the `must_contain` text, and again when it is back. Offer it once, and sign up only after the owner says yes: the owner signs up (about 5 minutes); Claude creates the monitor and sends one test alert. The owner only reads these alerts: an outage that lasts past the next scheduled check is picked up there too.
   - **Everything else: checks without Claude (when the repository is on GitHub).** A GitHub Actions workflow runs `health` about three times a day, and `links`, `expiry`, `selftest` and a run count daily at a quiet hour for the site's readers. Follow the `unattended-run` skill (`../unattended-run/SKILL.md`) for anything scheduled. A small wrapper retries a failing mode once after two minutes, prints a notice annotation titled with the mode whose text is the whole output with newlines escaped as `%0A` (`::notice title=health::OK health (1431 ms)`), opens or updates one issue per mode labelled `site-monitor` when it still fails, and closes that issue when the mode passes again. UNVERIFIED lines never open an issue; `summary` lists them weekly. The same problem seen again adds nothing to the issue and wakes nobody.
   - **The checks check themselves.** `selftest` fails when the script stops catching a planted fault. The daily run count fails when health ran fewer times than the schedule allows for (GitHub drops some runs; allow for that), when the fix workflow failed, or when a `site-monitor` issue stayed open for days. Each opens an issue like any failing mode, so the same fix path handles it: the checks repair themselves instead of reporting to the owner.
   - **Fixes: one Managed Agent run per new problem (optional, paid by API credits; set it up only after the owner agreed to the cost).** When the wrapper opens or changes an issue it starts a workflow (`workflow_dispatch` with the issue number, because a label added with the run's own token starts no workflow) that runs `scripts/managed_agent_run.py`: one Claude Managed Agents session reads the issue, re-runs the check, and ends with a report and, for a fix, a `patch` block. The workflow posts the report on the issue and opens a PR from the patch, so the sandbox gets only a read-only token. No Claude runs on a day with no problem. Without an agent, use the follow-up run below.
   - **Link-only fixes land by themselves, where the repository allows it.** If the repository's rules let a moved link be replaced without review, the workflow checks mechanically that the patch changes only link targets in content files, runs the repository's checks, pushes the change to the CMS with a dedicated low-privilege account whose password is a repository secret, and merges. A repository variable switches this off; any change to words stays a normal PR under the repository's review gate.
   - **Without GitHub Actions: checks run by Claude.** This is the thread rung of `rules/usage-ladder.md`, for a repository where no cron or CI can run the script. Each scheduled run is `python3 <devkit>/scripts/site_monitor.py <mode> --repo . --log <log>` (`<devkit>` is `~/.claude/skills/devkit` on a Mac, `/opt/claude-devkit` in the cloud setup script), a few times a day for `health` and daily for `links`, `expiry` and `selftest`. The stored prompt is the command and one line: "If it exits 0, resolve the thread, end with no reply and read nothing else; otherwise follow 'When a check fails' in the site-monitor skill." Run `summary --log <log>` weekly.
5. Keep the run log outside Git (it is operational data). With GitHub Actions the run history is the log.
6. Register the site in the search engine's webmaster tool (Google Search Console) and submit the sitemap. It shows pages Google cannot index and how the site performs in search, with no tracking script on the site. Verification adds a DNS record or a meta tag, a site-wide change: follow the repository's rules for those.
7. Confirm the host keeps automatic backups and how to restore one; keep the content's source in Git.
8. Tell the owner where real visits show up. The checks and the pinger hit the site all day, so a host's own access counter (which reads the server log) counts them with the readers. Every check sends the User-Agent `site-monitor/1.0`; `visits` reads the host's raw access logs and counts people apart from the monitor and other robots. Search Console counts only people arriving from Google search, so checks never reach it. The people column is an upper bound: robots posing as browsers and the owner's own visits stay in it.

## Follow-up of an open issue

The Managed Agent run above is the follow-up. Where no agent is set up, a Claude scheduled run every few hours (the costliest rung of `rules/usage-ladder.md`: move it into the daily or weekly run when one exists) lists open issues labelled `site-monitor`, ends at once when there are none (no message, resolve the thread, read nothing else), and otherwise re-runs the issue's mode once with `site_monitor.py <mode> --repo <checkout>` and follows "When a check fails". It comments on the issue what it found and did, in the repository's language, and closes it when the check passes. An issue that only waits on the owner and already has a report gets nothing more.

## Weekly run

1. Read the repository's `CLAUDE.md` and the site notes the stored prompt names. Run `site_monitor.py summary --actions <owner>/<repo> --days 7` (checks in GitHub Actions) or `summary --log <log> --days 7`. If health ran far fewer times than the schedule would, say the scheduler skipped runs: GitHub delays and drops scheduled workflows under load.
2. List the `site-monitor` issues opened or closed in the week and what was done on them. Finish what the agent could not: an issue still open, or an agent PR that changes the checks themselves, gets a fix or a merge under the repository's rules and `rules/pr-flow.md`, with no question to the owner unless the rules reserve the step for them.
3. Open the "open in a browser" links from `summary` (they refuse robots) when a browser is available, and treat one as broken only if a person sees an error; otherwise list them in the report.
4. If the owner's machine is reachable with a browser signed in to the site's Search Console, and the repository allows it, read (never change) the pages Google could not index. Skip this step otherwise. Copy no traffic numbers into Git.
5. Report with the `owner-report` skill: uptime share, home page median and slowest-5% time, what was fixed, pages Google could not index. Then resolve the thread.

## When a check fails

Changes to published content go through its review gate; an open PR with the fix counts as done for the report.


- **OK:** say nothing. A run with nothing done sends no message.
- **FAIL:** run the same mode again once; a single timeout is noise. If it still fails, find the cause and fix it before telling anyone:
  - A link that answers 404 or 410: find where the same document moved (the publisher's own site first) and replace the link through the repository's normal edit flow. If the document is gone, cite another primary source or remove the sentence that relied on it.
  - A scheduled post that is not public: open the post's URL directly first (a cached sitemap can lag), then check the post's state in the CMS and publish it at its approved time if that approval is on record.
  - The site or many pages down: check from a second network (the owner's machine, if connected) to rule out the monitor's own network, then look at the host's status page.
  - Anything that needs a step the repository's rules reserve for the owner (production settings, money, keys): do every part you may do, then ask once.
- **Expiry:** a TLS certificate that renews automatically (Let's Encrypt) and is under 14 days has failed to renew: check the host's TLS settings. A domain under 30 days: check auto-renew at the registrar and tell the owner if payment is needed.
- **WordPress security release missing:** core updates are site-wide; if the repository's rules let you update, do it, otherwise ask once with the version and the release notes link. Recommend turning on automatic minor (security) updates once, so this rarely fires.
- **UNVERIFIED:** the host refuses automated readers, or is listed in `browser_hosts` and stalls or throttles them. It is not a failure: nobody is woken for it, and the weekly run opens the list in a browser. Treat a link as broken only if a person would see an error.
- **Visit counts:** when the weekly or monthly review needs readers' numbers, download the host's raw access logs (on the owner's machine if the host panel needs their login) and run `visits <logs>`. Report the people columns; the counts are operational data, so never commit them.
- **Report** in one short message: what broke, what you did, and anything left for the owner. Lead with what was done.

## Why this shape

The owner wants problems handled, not forwarded: the message should say what was already done. The script never decides fixes; it only answers "is the public site whole right now", so the same script works for any site.
