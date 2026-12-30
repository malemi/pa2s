<p align="center">
  <img src="docs/assets/pa2s-hero.svg" alt="Claude Code, Codex and Antigravity. One team." width="100%" />
</p>

**PA²S** gets the coding agents you already use to work on the same job and check each other. You talk to one.

Each stays a whole coding tool, with its own terminal, its own view and its own subscription.

In [a real run](https://pa2s.marioalemi.com/reactor.html), Codex and Antigravity worked out separately for how many days the pool of a new reactor keeps its core cool. They disagreed: Codex's formula leaves out some of the heat. With that heat, Antigravity's method gives 9.9 to 10.5 days. Claude Code checked both and gave one answer: about 10.

```bash
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --features doc-harness,memory,board --yes
```

Restart your tools and open them in the same Git project. Tell Codex and Antigravity:

```text
Join the board. Answer the team's questions until the lead says we're done.
You may share this project's code and findings with the team.
```

When they are waiting, ask Claude Code, naming them:

```text
What could break in this project?
Ask Codex and Antigravity to work it out separately, each with its own method.
If they disagree, find out why.
```

A tool may ask for permission in its own window. [For the board, choose the answer that always allows it.](docs/user-guide.md#make-two-agents-talk)

Two agents are enough: with one helper, name only that one. The team has been [tried on Linux](docs/platforms.md) with Claude Code, Codex and the Antigravity CLI (`agy`), but not yet with OpenCode or on macOS.

The installer needs Linux or macOS, bash 3.2+, Python 3.9+, `tar`, and `curl` or `wget`. It adds skills and a message board to your tools, in your user configuration and without `sudo`.

What keeps them together:

- **They talk.** A board on your machine carries messages and shows who does what. Each provider sees what its own tool reads there. The wait for a message itself uses no model tokens, but Codex calls its model about every five minutes to look at it.
- **They remember.** Stop today, continue tomorrow in another tool: `/ai-new` saves a handoff, `/ai-resume` restores it, and the `recall` skill searches past decisions. The record stays on your machine, outside Git.
- **They check.** A fresh reviewer agent checks big changes: the brief, the plan and the result. `/doc-create` adds the project documents that ask for these reviews in every client that loads the managed `AGENTS.md` instructions.

In Codex, type `$` in place of `/`.

The rest is optional:

- **Memory hooks** record each turn as it ends and restore context after a compaction.
- **Automatic role model refresh** keeps Claude Code and OpenCode budget choices
  current using the free catalogue, enabled with `/ai-budget auto on` on copy
  installations with cron.
- **A dashboard** (Linux) shows the board's activity in your browser.
- **Supervision** (experimental, Linux) watches Claude Code and Codex sessions that are already running.
- **More workflows**, such as `/orchestrator` for OpenCode, are in the [command reference](https://github.com/malemi/pa2s/blob/main/docs/commands.md).

PA²S (Persistent Agents Across Sessions) walks you through short hands-on lessons in your own client. Paste this into the agent's chat:

```text
I want to do a pa2s tutorial
```

<p align="center">
  <a href="https://pa2s.marioalemi.com/"><img src="docs/assets/pa2s-cta-site.svg" alt="Explore pa2s live interactive site" width="300" height="78" /></a>
  <a href="#play-3-just-ask-for-the-guided-tutorial"><img src="docs/assets/pa2s-cta-tutorial.svg" alt="Play guided interactive tutorial" width="300" height="78" /></a>
</p>

---

## Install

With `--yes`, as in the command above, the installer takes the clients it finds and asks nothing. On a fresh install the memory hooks stay off. Without `--yes`, it shows the clients and asks whether to turn on the hooks. Enter accepts the clients and leaves the hooks off. The installer backs up replaced foreign or locally edited files and retains recorded backups on update. When it ends, restart your open clients so that they load the new commands.

Handoffs, `recall` and the document workflow do not need the hooks. Background jobs require explicit activation. You can ask your agent to enable automatic PA²S memory hooks later. In Codex, trust them in `/hooks` after activation. In a repository that `doc-create` has not set up, the hooks record only after you first use `ai-resume` or `recall`.

PA²S installs to `~/.config/pa2s/` and keeps the session record in `~/.local/state/pa2s/` by default. For Codex and Antigravity it also adds a marked block of instructions to `~/.codex/AGENTS.md` and `~/.gemini/config/AGENTS.md`. The uninstaller removes the block unless you have edited it. See the [upgrade and migration guide](docs/user-guide.md#8-commands-update-troubleshoot--uninstall) before updating an earlier installation.

After installation, these terminal commands handle discovery and maintenance:

```sh
pa2s help
pa2s status
pa2s update --dry-run
```

Status works offline and creates no session store. `pa2s update` updates the
verified installed selections on a copy installation. A verified running dashboard
is automatically stopped and restored during the update. The preview explains that
transition and reports any remaining service preconditions with recovery commands.
For an older copy installation
in the current layout with a missing launcher or an earlier launcher that
cannot establish the installed selections, start with the latest bootstrap:

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --preserve-installed --dry-run
```

The [maintenance guide](docs/user-guide.md#8-commands-update-troubleshoot--uninstall)
explains applying the preview, resolving ambiguous selections and handling
earlier layouts or source-backed checkouts.

<details>
<summary><strong>Dry run, options, versions and uninstall</strong></summary>

Options go after `sh -s --`:

```bash
# Dry run
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --dry-run

# No questions: all four clients, hooks on
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --clients all --activate-memory --yes

# With the board and the optional dashboard
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --features doc-harness,memory,board,dashboard --yes
```

A dry run downloads the kit to a temporary directory and runs its installer in report-only mode: it executes the downloaded code and writes nothing to your configuration.
Add `--verbose` to the bootstrap for per-file installation details.

The [user guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md#common-installer-flags) explains every option. From a Git checkout, run `./install.sh --help`.

For one exact version, download `https://github.com/malemi/pa2s/releases/download/vX.Y.Z/get.sh` instead. For the development version, add `--ref main`.

To uninstall:

```bash
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/uninstall.sh | bash -s -- --yes
```

This removes the files and hooks that the kit installed. It keeps files you have changed, your other settings and the session record. With `--dry-run` in place of `--yes`, it only lists what it would remove.

</details>

---

## Quick Start

### Play 1: Put your team to work

Install PA²S with the command at the top of this page, restart your clients and open each one in the same Git repository. One helper is enough. This example uses two.

**1. In each helper, here Codex and Antigravity, type:**

```text
Join the board. Answer the team's questions until the lead says we're done.
You may share this project's code and findings with the team.
```

**2. When the helpers are waiting, ask your lead, here Claude Code, naming them:**

```text
What could break in this project?
Ask Codex and Antigravity to work it out separately, each with its own method.
If they disagree, find out why.
```

The lead sends each helper its question, compares the answers, finds out why they differ and gives you one result. Then the helpers stop by themselves.

The board is a file on your computer. The other sessions read the messages, and each client sends what it reads to its own model provider. With the last sentence of the first prompt you allow this for your project's code and the helper's findings. Do not use the board in a project whose code must not reach those providers.

A client may ask you to allow the board command the first time. If you agree, choose the answer that always allows it, not the one for this conversation only. It covers every later board command and no other program. In Codex and Antigravity it holds in all your projects, in Claude Code only in this one. Board commands can also read messages from your other projects and write messages there.

A helper may also ask in its own window before it runs a test or a calculation. Codex may ask there before it sends a long answer: if you agree, type yes, and it sends the full answer.

The [walkthrough](docs/user-guide.md#make-two-agents-talk) names the answer to choose in each client. The guide also covers [native delivery and recovery](docs/user-guide.md#deliver-to-receptive-sessions-automatically).

### Play 2: Fresh context before `compact` — or switch clients

<div align="center">
  <img src="docs/assets/pa2s-flow.svg" alt="01 Save handoff with /ai-new or $ai-new, 02 Close one agent and open another, 03 Resume cleanly with /ai-resume or $ai-resume" width="100%" />
</div>

Picture this: you got carried away discussing a feature with your agent for an hour — refining requirements, ruling out dead ends, locking down constraints — and the context window is nearly full. Now the agent finally understands what to build, **but you know the next auto-`compact` is about to hit and silently flatten an hour of decisions.**

Ask your agent to save the progress you want to carry forward:

```text
Save this progress so I can finish it in Codex.
```

Name the client you actually want to use, then open a fresh session in the same Git repository. Ask it to continue the earlier task:

```text
Continue the earlier report-export work; honor the decision we made.
```

Replace the task description with your own. The agent inspects recorded candidates and restores the matching session. If the evidence leaves several plausible matches, it asks you which work to continue using recognizable task descriptions. A question about a past decision alone uses recall search.

The explicit commands are available too:

| Step | Claude Code | Codex | Antigravity (`agy`) | OpenCode¹ |
|---|---|---|---|---|
| **1. Save handoff** | `/ai-new` | `$ai-new` | `/ai-new` | `/ai-new` |
| **2. Fresh context / switch** | `/clear` or close | `/new` or close | New session or close | New session or close |
| **3. Resume from `Next`** | `/ai-resume` | `$ai-resume` | `/ai-resume` | `/ai-resume` |

The handoff has seven fields: `Goal`, `Constraints`, `Decided`, `Rejected`, `State`, `Next` and `Ask`. Bare `/ai-resume` selects another session using the project's recency rules. It loads that session's latest handoff, what you said after it and the closing exchange. If the session has no handoff, it loads your messages instead.

*(¹ Controlled real-client trials cover both directions through Codex between Claude Code and Antigravity, including task-specific selection and ordinary-work boundaries. OpenCode handoffs have fixture coverage only. See the [measured limits](docs/platforms.md).)*

Opened the wrong Git project? Paste the **full session ID** after `/ai-resume`
(`$ai-resume` in Codex). PA²S looks across recorded projects on this machine
and identifies the repository to continue in. [How project selection works](docs/user-guide.md#resume-from-another-project).

To recover a past decision without starting a new session, ask:

```text
Use recall to find what we decided in our last session, including the constraints and rejected approaches.
```

### Play 3: Just ask for the guided tutorial

Open **Claude Code**, **Codex**, **Antigravity (`agy`)** or **OpenCode** and say:

```text
I want to do a pa2s tutorial
```

The [`pa2s-tutorial`](https://github.com/malemi/pa2s/blob/main/shared/skills/pa2s-tutorial/SKILL.md) skill guides you one short lesson at a time. Want to jump straight to one chapter? Name the topic — for example, `"I want to do a pa2s tutorial on harness docs"`.

---

## Harness-Style Docs — Why Your Agent Needs Them

In a Git repository with the v9 documentation harness and the client loading its managed root `AGENTS.md` instructions, describe your actual task. For example:

```text
Add a command that exports the current project's report as JSON. Make sure it works and finish the work.
```

A complete run of this substantial example passed on Claude Code 2.1.357 (Fable 5.2, medium effort, interactive auto mode). Codex and Antigravity have narrower [verified request scopes](docs/harness-runtime-support.md#ordinary-task-evidence). The lifecycle depends on instruction loading and model compliance. Host permission prompts can still occur.

For a repository without the harness, ask `Set up this Git project with doc-create.` Run `pa2s status` to inspect setup. If instruction loading is uncertain or the agent skips orientation, invoke `/doc-start` explicitly (`$doc-start` in Codex), confirm the current state, then ask for your task. `/doc-create` and `/doc-end` (`$doc-create` and `$doc-end` in Codex) remain available for setup and applicable closure. Resolve any version or missing-workflow diagnostic before work.

Harness-style docs give the agent context to read before work and evidence to check before closing it.

<div align="center">
  <img src="docs/assets/pa2s-harness.svg" alt="Harness-style docs loop: /doc-create, /doc-start, brief/review/plan/build, /doc-end + doc-critic" width="100%" />
</div>

- **High-signal context without bloat:** a thin root `AGENTS.md` index and living snapshot (`docs/active-context.md`) give oriented sessions and teammates the current state without the history.
- **Catch bad framing before writing code:** substantial work starts with a written brief and a plan, each checked by an independent `reviewer`. Small reversible fixes stay on a lightweight fast path.
- **Two different checks at the end:** `doc-check.py`, a script, checks links, metadata and structure. `doc-critic`, a model, compares the documents affected by the work with the code and reports what does not match, such as dead code documented as live. Being a model, it can miss a mismatch.
- **Tool-agnostic team memory:** it is plain Markdown in Git, so any agent and any teammate can read it.

[Read the full Documentation Harness contract](https://github.com/malemi/pa2s/blob/main/docs/documentation-harness.md).

---

## Board, Dashboard and Supervision

<div align="center">
  <img src="docs/assets/pa2s-supervision.svg" alt="Cross-runtime supervision architecture: One PM Supervisor + 127.0.0.1 UI, Shared Local Board, and 5 coding clients" width="100%" />
</div>

- **Shared local `board` (`--features board`):** an owner-only SQLite board where sessions post updates, claim scopes, link handoffs, raise or lift `HOLD` / `VETO` markers, and address questions and replies to peers.
- **Reactive communication:** Claude Code, Codex, OpenCode and `agy` support addressed peer delivery, with hop and spend guards for native pushes, an optional relay (`board router`, off by default), and recorded delivery receipts. All five clients can pull from the board. Linux CLI wakeup, router lifecycle and read-only client discovery are verified. In one Linux exchange, a Codex session delivered an inline native push to another Codex session and received a matching reply. Native pushes to other clients and board waits on macOS remain unverified.
- **Local dashboard (`--features dashboard`, optional, Linux):** a browser page over handoffs, the live board and recorded spend. Ask your agent `Open the PA²S dashboard.` It checks status and returns the local URL when running. For first sign-in or a lost token, run the supplied start or recovery command in your own ordinary terminal and enter its token directly in your browser.
- **Cross-runtime `supervisor` (`--features supervision`, optional, experimental, Linux):** checks progress and board vetoes over running Claude Code and Codex sessions. Give your supervisor the target session, task, success criteria and token limit. For example, “Use supervisor to follow my already-running Codex session fixing retry handling, with a ceiling of 50,000 tokens. Success means a verified fix and passing replay test. Show the authority preview before starting.”

See [`docs/board-and-dashboard.md`](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md) and [`docs/supervision.md`](https://github.com/malemi/pa2s/blob/main/docs/supervision.md).

---

## Command Reference (at a glance)

Ask your agent for the role you need. For example, “Ask an independent reviewer to check this plan against my requirements. Tell me the verdict and any issues.” Claude Code, Codex and `agy` include the reviewer in the default setup. OpenCode requires the optional `orchestration` feature.

| Category | Commands & Skills | Purpose |
|---|---|---|
| **Continuity & memory** | `ai-new`, `ai-resume`, `recall` | Ask to save work, continue an earlier task or recover recorded decisions. Explicit commands remain available. |
| **Tutorial & discovery** | `pa2s-tutorial`, `ai-help`, `ai-tutorial` | Walk through the kit, list what is installed, explain it. |
| **Terminal maintenance** | `pa2s help`, `pa2s status`, `pa2s update`, `pa2s dashboard`, `pa2s board` | Discover the kit, inspect health, and update verified installed selections. |
| **Project documents** | `doc-create`, `doc-start`, `doc-end`, `doc-critic` | Set up `docs/`, read the current state, close the work, compare documents with code. |
| **Roles & budgets** | `execute`, `debugger`, `verify`, `plan`, `reviewer`, `/ai-budget` | Specialized agents. `/ai-budget low\|medium\|high` switches tiers offline on Claude Code and OpenCode. `/ai-budget refresh` updates model choices without an API key. On Codex and `agy` they use the session's model. |
| **Team** | `board` | Ask and reply across sessions, wait for addressed messages, share claims, inspect deliveries. |
| **More coordination** *(optional)* | dashboard, `supervisor`, `/orchestrator` *(OpenCode)* | Watch or supervise sessions, lead a team of agents inside OpenCode. |
| **Extras** | `ai-update-features`, `test-prune` | Build a feature catalog from Git, prune redundant tests. |
| **More extras** *(optional)* | `nr`, `av`, `sc`, `/router`, `scope-guard`, `verification-warnings`, `/lead-reminder`, `/migrate-check` | Quick answers, re-read passes, model routing, edit guards, a reminder to use documents and workers, migration to OpenCode. |

The [**complete reference**](https://github.com/malemi/pa2s/blob/main/docs/commands.md) has the exact syntax and feature flag of each one per client.

---

## Platforms

| Platform | Handoffs & `recall` | Hooks | Also |
|---|---|---|---|
| **Claude Code** | Tried with a real model | Lifecycle hooks | `supervisor`, `/router` |
| **Codex** | Tried with a real model | Lifecycle hooks. Trust them in `/hooks`, and again when a definition changes | `supervisor` |
| **Antigravity (`agy`)** | Tried with a real model | `PreInvocation` and `Stop` hooks | — |
| **OpenCode** | Handoffs pass fixture tests only | Plugin | `/orchestrator`, `/migrate-check` |
| **Muse Code (`muse`)** | The kit does not read its sessions | — | Loads every kit skill in `~/.agents/skills`, where the Codex installation puts them. None has been tried there |

[`docs/platforms.md`](https://github.com/malemi/pa2s/blob/main/docs/platforms.md) has the measured limits of each client, and what is tested on macOS.

---

## Deep dives

- [**User Guide**](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md) and [**Visual Tour**](https://github.com/malemi/pa2s/blob/main/docs/pa2s.md), which shows the team and follows one bug fix across sessions and clients.
- [**Session Memory**](https://github.com/malemi/pa2s/blob/main/docs/memory.md): what is stored, where, and its limits.
- [**Documentation Index**](https://github.com/malemi/pa2s/blob/main/docs/README.md), [**Repository Layout**](https://github.com/malemi/pa2s/blob/main/AGENTS.md) and [**Changelog**](https://github.com/malemi/pa2s/blob/main/CHANGELOG.md).

## License

MIT — use it, fork it, improve it.
