---
name: site-monitor
description: Watch a published website after launch - hourly health checks, daily link and TLS/domain expiry checks, a weekly uptime summary, and visit counts that keep people apart from robots - and respond by fixing first and reporting what was done. Use when setting up monitoring for a site, or when a scheduled monitoring run fires.
---

# Site monitor

The repository's `CLAUDE.md` and the project instructions win where they differ.

A site that is live needs someone to notice when it breaks. `scripts/site_monitor.py` in this plugin checks the public site from outside, with no keys and no install, and the steps below turn its output into action.

## Set up (once per site)

1. Add `site_monitor` to the repository's `.claude/devkit.json`. The script's docstring lists the keys. Put affiliate or tracking hosts in `skip_hosts`, and the site's own redirect links (for example `/go/`) in `no_follow_prefixes`, so a check never counts as a click. If the repository knows which posts should be public by now (scheduled posts), give a command in `expect_cmd` that prints their slugs.
2. Run `health`, `links` and `expiry` once and read the output. Fix what fails before scheduling.
3. Keep the run log outside Git (it is operational data), in a place that outlives a session, such as a project's shared files folder. Pass it with `--log` on every run.
4. Schedule the checks, after the owner agreed to monitoring. Follow the `unattended-run` skill (`../unattended-run/SKILL.md`) for every scheduled task.
   - **Checks without Claude (preferred when the repository is on GitHub).** A GitHub Actions workflow runs `health` hourly and `links` plus `expiry` daily at a quiet hour for the site's readers. A small wrapper retries a failing mode once after two minutes, prints a notice annotation titled with the mode whose text is the first output line (`::notice title=health::OK health (1431 ms)`), opens or updates one issue per mode labelled `site-monitor` when it still fails, and closes the health issue when health passes again. Claude then needs two scheduled tasks: a **follow-up run** every few hours and a **weekly run** (both below). A healthy follow-up run costs one API call.
   - **Follow-up by a Managed Agent (optional, paid by API credits).** Instead of the follow-up run below, the wrapper also starts a workflow (`workflow_dispatch` with the issue number, because a label added with the run's own token starts no workflow) that runs `scripts/managed_agent_run.py`: one Claude Managed Agents session reads the issue, re-runs the check, and ends with a report and, for a fix, a `patch` block. The workflow posts the report on the issue and opens a PR from the patch, so the sandbox gets only a read-only token. It wakes Claude only when there is a problem, minutes after it is found.
   - **Checks run by Claude.** Each scheduled run is `python3 <devkit>/scripts/site_monitor.py <mode> --repo . --log <log>` (`<devkit>` is `~/.claude/skills/devkit` on a Mac, `/opt/claude-devkit` in the cloud setup script), hourly for `health` and daily for `links` and `expiry`. The stored prompt is the command and one line: "If it exits 0, resolve the thread, end with no reply and read nothing else; otherwise follow 'When a check fails' in the site-monitor skill." Run `summary --log <log>` weekly.
5. An outside uptime pinger (for example a free 5-minute service) still alerts when the scheduler or Claude stops, but its alerts only email the owner. Offer it once only if someone will act on those emails, and sign up only after the owner says yes.
6. Register the site in the search engine's webmaster tool (Google Search Console) and submit the sitemap. It shows pages Google cannot index and how the site performs in search, with no tracking script on the site. Verification adds a DNS record or a meta tag, a site-wide change: follow the repository's rules for those.
7. Confirm the host keeps automatic backups and how to restore one; keep the content's source in Git.
8. Tell the owner where real visits show up. The checks hit the site every hour, so a host's own access counter (which reads the server log) counts them with the readers. Every check sends the User-Agent `site-monitor/1.0`; `visits` reads the host's raw access logs and counts people apart from the monitor and other robots. Search Console counts only people arriving from Google search, so checks never reach it. The people column is an upper bound: robots posing as browsers and the owner's own visits stay in it.

## Follow-up run (checks in GitHub Actions)

1. List open issues labelled `site-monitor`. If there are none, end: no message, resolve the thread, read nothing else.
2. Otherwise read the repository's `CLAUDE.md`, re-run the issue's mode once with `site_monitor.py <mode> --repo <checkout>`, and follow "When a check fails".
3. Comment on the issue, in the repository's language, what you found and did, and close it when the check passes. An issue that only waits on the owner and already has your report gets nothing more, and the run sends no message.

## Weekly run

1. Read the repository's `CLAUDE.md` and the site notes the stored prompt names. Run `site_monitor.py summary --actions <owner>/<repo> --days 7` (checks in GitHub Actions) or `summary --log <log> --days 7`. If health ran far fewer times than an hourly schedule would, say the scheduler skipped runs: GitHub delays and drops scheduled workflows under load.
2. List the `site-monitor` issues opened or closed in the week and what was done on them.
3. If the owner's machine is reachable with a browser signed in to the site's Search Console, and the repository allows it, read (never change) the pages Google could not index. Skip this step otherwise. Copy no traffic numbers into Git.
4. Report with the `owner-report` skill: uptime share, home page median and slowest-5% time, what was fixed, pages Google could not index. Then resolve the thread.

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
- **UNVERIFIED:** the host refuses automated readers. Open the link in a browser; treat it as broken only if a person would see an error.
- **Visit counts:** when the weekly or monthly review needs readers' numbers, download the host's raw access logs (on the owner's machine if the host panel needs their login) and run `visits <logs>`. Report the people columns; the counts are operational data, so never commit them.
- **Report** in one short message: what broke, what you did, and anything left for the owner. Lead with what was done.

## Why this shape

The owner wants problems handled, not forwarded: the message should say what was already done. The script never decides fixes; it only answers "is the public site whole right now", so the same script works for any site.
