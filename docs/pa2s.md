# PA²S · Persistent Agents Across Sessions

**[Install in one line](https://github.com/malemi/pa2s/blob/main/README.md#install) · [Quick Start](https://github.com/malemi/pa2s/blob/main/README.md#quick-start--play-with-it-in-60-seconds) · [Command Reference](https://github.com/malemi/pa2s/blob/main/docs/commands.md) · [User Guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md) · [Platforms](https://github.com/malemi/pa2s/blob/main/docs/platforms.md)**

<div align="center">
  <img src="assets/pa2s-flow.svg" alt="Save with /ai-new or $ai-new, close or switch clients across Claude Code, Codex, agy, and OpenCode, resume cleanly with /ai-resume or $ai-resume" width="100%" />
</div>

At 6:04 yesterday you finally reproduced the bug in **Codex**. At 9:02 this
morning you open **Antigravity (`agy`)** or **Claude Code** and a fresh session
asks what you are working on.

You can spend ten minutes re-explaining yesterday, or you can pick up straight
from the next step.

---

## 01 · MEMORY — *“What did we actually decide?”*

When a project has session memory, PA²S indexes your conversations privately on
your machine across **Claude Code**, **Codex**, **Antigravity (`agy`)**, and
**OpenCode**. Instead of hunting through scrollback, just ask your agent:

```text
What did we decide yesterday about duplicate checkout invoices, and what did I reject?
```

Your agent invokes `recall` (a skill on Claude Code, Codex, and Antigravity
CLI, `/recall` on OpenCode), searches your recorded prompts, assistant
answers, and handoffs from imported sessions, and helps you recover prior
decisions and rejections even after compaction.

[What gets stored and where](https://github.com/malemi/pa2s/blob/main/docs/memory.md)

---

## 02 · CONTINUITY — *“The test still fails. Good. We know where to start.”*

Imagine a checkout service that sends two receipts whenever a payment request
is retried. At the end of a debugging session in **Codex**, type `$ai-new`. The
agent writes a seven-field handoff only when you ask. Here is an example.

- **Goal** — One payment produces one receipt, even on retry.
- **Constraints** — Keep the payment gateway idempotency key untouched.
- **Decided** — Reproduce via the retry integration test before changing workers.
- **Rejected** — Patching the payment service (it already charges the card once).
- **State** — Retry test reproduces two receipt emails reliably.
- **Next** — Check whether both requests enqueue a notification job.
- **Ask** — None.

Next morning, close Codex, open **Antigravity (`agy`)** or **Claude Code** in
the same repository, and type `/ai-resume`. No session ID to paste to resume a
project session (or pass an ID prefix or session name to target one
explicitly): PA²S reads your local per-project store, selects among the
project's other sessions (deprioritizing still-running Claude Code sessions when
another candidate exists, so an older non-running candidate may be selected),
loads its latest valid handoff when recorded and imported (falling back to
available operator messages and the closing exchange when a session lacks a
valid checkpoint or has an incomplete import), and helps you continue from
`Next` or the available context.

*(Claude Code, Codex, and Antigravity CLI handoffs are verified with a real model; OpenCode’s `/ai-new` and `/ai-resume` install the same way and are verified with a fixture provider only.)*

---

## 03 · FREEDOM — *Switch tools without losing the thread*

Lock-in happens when your workflow lives only inside one vendor’s proprietary
state. PA²S keeps durable project decisions in plain Markdown inside your Git
repository:

- A **brief** explains why the work exists and what is out of scope.
- An **execution plan** tracks milestones, owners, and real-world checks.
- A tiny **snapshot** (`docs/active-context.md`) holds what is true right now.

Start in **Codex**, continue in **Antigravity (`agy`)** or **Claude Code**, run
an in-session lead in **OpenCode**, or coordinate via the shared local `board`
with **Muse Code (`muse`)**: the files in Git belong to the project, while each
client contributes what its runtime supports.

[Check every platform’s capabilities](https://github.com/malemi/pa2s/blob/main/docs/platforms.md)

---

## 04 · TEAMWORK — *What does a teammate get after `git pull`?*

Your local session transcripts, `recall` database, and local `board` stay
on your machine, outside the repository, so a push does not carry them.

What your teammate gets on `git pull` is the signal you chose to commit:

- The brief and execution plan for the checkout fix
- The architectural decision to enforce idempotency on the notification queue
- The current state in `docs/active-context.md`

When their agent starts in the repo, `doc-start` loads those documents in one
step so nobody re-debates settled choices.

---

## 05 · DISCIPLINE — *“All tests passed.” Which ones?*

Before writing a line of code for a substantial change, an independent
**reviewer** checks the brief and plan for hidden gaps. During implementation,
**debugger**, **execute**, and **verify** keep diagnosis separate from fixes.

Claude Code and OpenCode use role models selected by `/ai-budget`. Switch tiers
offline, refresh model choices from the free catalogue with `/ai-budget refresh`,
or opt into automatic refresh with `/ai-budget auto on` on a copy installation.
Codex and Antigravity (`agy`) roles inherit the session model. On OpenCode,
`doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and
`orchestration` for `build`, `plan`, `reviewer` and `orchestrator`. Meanwhile, the
harness-style docs loop — a thin `AGENTS.md`
index plus a living `docs/active-context.md` snapshot — keeps every fresh session
grounded. When work wraps up, `doc-end` runs a script that checks links, metadata
and structure, and `doc-critic`, a model that compares the documents affected by
the work with the code. The workflow asks for a check through the path your user
takes, not only unit tests.

[Follow the full lifecycle](https://github.com/malemi/pa2s/blob/main/docs/documentation-harness.md)

---

## 06 · LIVE COORDINATION & CONTROL ROOM

Working in **Codex** and want a running **Claude Code** session in the same
repository to check whether the retry fix covers a duplicate payment request?
With the optional board, ask Claude to register and wait for an addressed
message. Codex sends the question, Claude receives it, investigates and replies
on the board. Codex can wait for the answer at zero model tokens during the
shell wait. See the [two-session walkthrough](user-guide.md#make-two-agents-talk).

The board works on its own. Add the dashboard and experimental supervision
on Linux with `--features doc-harness,memory,board,dashboard,supervision`
([contract & boundary details](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md)).

- **Shared local `board`:** an owner-only local blackboard where **Claude Code**,
  **Codex**, **`agy`**, **OpenCode**, and **Muse Code** sessions post attributed
  notes, record scope claims, link handoffs, and raise or lift
  `HOLD` / `VETO` gates. Claude Code, Codex, OpenCode and `agy` support
  addressed reactive delivery and an optional relay with receipt tracking.
  Muse Code remains pull-only. Native transport writes have simulated
  coverage only, with live writes to external client daemons still unverified.
- **Cross-runtime `supervisor` (experimental, Linux-only):** one PM lead watching
  already-running Claude Code and Codex sessions. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.
- **Local `127.0.0.1` operator dashboard (Linux, dormant by default):** an ephemeral-token
  browser control room showing `recall` handoffs and the live `board` feed.
  The dashboard alone can read existing supervision tasks and recorded spend.
  Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature. *(Inside a single OpenCode workspace, **`/orchestrator`**
  runs an in-session engineering lead directly.)*

[Explore every command](https://github.com/malemi/pa2s/blob/main/docs/commands.md)

---

**Ready to play?**

```bash
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh
```

Then open a client with the tutorial skill and type **`"I want to do a pa2s tutorial"`** — or run
`/ai-new` → `/ai-resume` (Claude Code or Antigravity CLI; `$ai-new` → `$ai-resume`
in Codex) right away.

In your terminal, `pa2s help` lists maintenance commands, `pa2s status` checks
installation and project health without importing sessions, and
`pa2s update --dry-run` previews a preserving copy update. For older
installations and source-backed checkouts, see the
[maintenance guide](user-guide.md#8-commands-update-troubleshoot--uninstall).

To uninstall: `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/uninstall.sh | bash -s -- --yes` (`--dry-run` in place of `--yes` only lists what it would remove).
