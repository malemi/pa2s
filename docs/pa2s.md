# PA²S · Persistent Agents Across Sessions

**[Install in one line](https://github.com/malemi/pa2s/blob/main/README.md) · [Quick Start](https://github.com/malemi/pa2s/blob/main/README.md#quick-start) · [Command Reference](https://github.com/malemi/pa2s/blob/main/docs/commands.md) · [User Guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md) · [Platforms](https://github.com/malemi/pa2s/blob/main/docs/platforms.md)**

<p align="center">
  <img src="assets/pa2s-hero.svg" alt="Claude Code, Codex and Antigravity. One team." width="100%" />
</p>

**PA²S** gets the coding agents you already use to work on the same job and check
each other. You talk to one.

In [a real run](https://pa2s.marioalemi.com/reactor.html), **Codex** and
**Antigravity (`agy`)** worked out separately for how many days the pool of a new
reactor keeps its core cool. They got 11 days and 10.5 days. **Claude Code** found
out why they disagreed and gave one answer: about 10 days.

[Put your own team to work](https://github.com/malemi/pa2s/blob/main/README.md#play-1-put-your-team-to-work)

---

## What keeps them together

- **They talk.** A board on your machine carries messages and shows who does
  what: [part 06](#06--live-coordination--control-room).
- **They check.** A fresh reviewer agent checks big changes:
  [part 05](#05--discipline--all-tests-passed-which-ones).
- **They remember.** Stop today, continue tomorrow in another tool. This is
  where the tour starts.

<div align="center">
  <img src="assets/pa2s-flow.svg" alt="Save with /pa2s-save or $pa2s-save, close or switch clients across Claude Code, Codex, agy, and OpenCode, resume cleanly with /pa2s-resume or $pa2s-resume" width="100%" />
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

Your agent invokes `pa2s-recall` (a skill on Claude Code, Codex, Antigravity CLI
and OpenCode, with `/pa2s-recall` also available on OpenCode), searches your
recorded prompts, assistant answers and handoffs from imported sessions, and
helps you recover prior decisions and rejections even after compaction. A
decision-only question remains a search.

[What gets stored and where](https://github.com/malemi/pa2s/blob/main/docs/memory.md)

---

## 02 · CONTINUITY — *“The test still fails. Good. We know where to start.”*

Imagine a checkout service that sends two receipts whenever a payment request
is retried. At the end of a debugging session in **Codex**, ask:

```text
Save this progress so I can finish it in a fresh session.
```

Name the destination if you want to switch clients. The agent writes a
seven-field handoff when you ask it to preserve progress. Here is an example.

- **Goal** — One payment produces one receipt, even on retry.
- **Constraints** — Keep the payment gateway idempotency key untouched.
- **Decided** — Reproduce via the retry integration test before changing workers.
- **Rejected** — Patching the payment service (it already charges the card once).
- **State** — Retry test reproduces two receipt emails reliably.
- **Next** — Check whether both requests enqueue a notification job.
- **Ask** — None.

Next morning, close Codex and open **Antigravity (`agy`)** or **Claude Code** in
the same repository. Ask:

```text
Continue the earlier duplicate checkout receipt investigation; honor the decision we made.
```

PA²S provides the recorded candidates for the project. The agent finds the
earlier task, restores its handoff, subsequent operator messages and closing
exchange, and continues from the available context. When the evidence leaves
several plausible candidates, it asks you which work to continue. You can also
use the explicit `/pa2s-save` and `/pa2s-resume [ID-OR-NAME]` commands (`$` in Codex).
Bare resume selects another session using the project's existing recency rules.

Controlled native TUI trials cover four transitions through Claude Code, Codex
and Antigravity CLI, including earlier-task selection, pending outputs and
ordinary-work boundaries. OpenCode handoffs and conversational routing have
installed and fixture evidence only. [Read the handoff contract and measured
limits](memory.md#the-checkpoint).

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

If their client loads the managed root `AGENTS.md` instructions of the v9
harness, those instructions guide `doc-start` before source investigation.
Use `pa2s status` to inspect setup. If instruction loading is uncertain or
orientation is omitted, explicitly invoke `/doc-start` (`$doc-start` in Codex)
and confirm the project state before giving the agent the task. Use
`/pa2s-init` (`$pa2s-init` in Codex) if the repository has no harness.

---

## 05 · DISCIPLINE — *“All tests passed.” Which ones?*

For a substantial change, the harness calls for independent **reviewer** gates
on the brief and plan before implementation. During implementation, the agent
can use **debugger**, **execute**, and **verify** for bounded, independent work.

Claude Code and OpenCode use role models selected by `/pa2s-models`. Switch tiers
offline, refresh model choices from the free catalogue with `/pa2s-models refresh`,
or opt into automatic refresh with `/pa2s-models auto on` on a copy installation.
Codex and Antigravity (`agy`) roles inherit the session model. On OpenCode,
`doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and
`orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

With the managed instructions loaded, ask for the checkout fix in your own
words. The thin `AGENTS.md` index and living `docs/active-context.md` snapshot
provide context for orientation. For substantial work, approved milestones
precede `doc-end`. Applicable closure runs a mechanical check of links, metadata
and structure, `doc-critic` to compare affected documents with the code, and a
separate final development review before advancing the baseline. The workflow
asks for a check through the path your user takes. Explicit `/doc-end`
(`$doc-end` in Codex) remains available when closure is needed. A client can
still omit a workflow.

[Measured request scopes and setup fallback](user-guide.md#verified-ordinary-request-scopes) ·
[Follow the full lifecycle](https://github.com/malemi/pa2s/blob/main/docs/documentation-harness.md)

---

## 06 · LIVE COORDINATION & CONTROL ROOM

Working in **Claude Code** and want a running **Codex** session in the same
repository to check whether the retry fix covers a duplicate payment request?
Tell Codex: “Join the board. Answer the team's questions until the lead says
we're done. You may share this project's code and findings with the team.” Then
ask Claude to ask Codex. Claude sends the question, waits for the answer and
brings it to you. The wait itself uses no model tokens, but Codex calls its model
about every five minutes to look at it. With the last sentence you allow Codex to
send your project's code and its findings to Claude, and so to Claude's model
provider.

Several helpers work the same way. Give each one the same prompt, then talk
only to your lead, unless a helper asks for your permission. The lead sends each
helper its question, compares the answers, finds out why they differ and gives
you one result. Then the helpers stop by themselves. See the [walkthrough](user-guide.md#make-two-agents-talk).

The board works on its own. Add the dashboard and experimental supervision
on Linux with `--features doc-harness,memory,board,dashboard,supervision`
([contract & boundary details](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md)).

- **Shared local `board`:** an owner-only local blackboard where **Claude Code**,
  **Codex**, **`agy`**, **OpenCode**, and **Muse Code** sessions post attributed
  notes, record scope claims, link handoffs, and raise or lift
  `HOLD` / `VETO` gates. Claude Code, Codex, OpenCode and `agy` support
  addressed reactive delivery and an optional relay with receipt tracking.
  Muse Code remains pull-only. In one Linux exchange, a Codex session
  delivered an inline native push to another Codex session and received a
  matching reply. Native pushes to other clients and board waits on macOS
  remain unverified.
- **Cross-runtime `pa2s-supervise` (experimental, Linux-only):** one PM lead watching
  already-running Claude Code and Codex sessions. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.
- **Local `127.0.0.1` operator dashboard (Linux, dormant by default):** an ephemeral-token
  browser control room showing `recall` handoffs and the live `board` feed.
  Ask `Open the PA²S dashboard.` The agent checks credential-free status and
  gives you the verified local URL if running. For first login or a lost token,
  run the supplied start or recovery command in your own ordinary terminal and
  enter the displayed token directly in your local browser. Recovery signs out
  existing browser sessions and retains the verified configuration and local data.
  The dashboard alone can read existing supervision tasks and recorded spend.
  Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature. *(Inside a single OpenCode workspace, **`/pa2s-settings orchestrator`**
  requests the in-session engineering lead. If needed, use Shift+Tab to select Orchestrator.)*

[Explore every command](https://github.com/malemi/pa2s/blob/main/docs/commands.md)

---

**Ready to play?**

```bash
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --features doc-harness,memory,board --yes
```

Restart your clients and [put your team to work](https://github.com/malemi/pa2s/blob/main/README.md#play-1-put-your-team-to-work). You can also open a client with the tutorial skill and type **`"I want to do a pa2s tutorial"`**, or ask your agent to save your progress for a fresh session. Explicit `/pa2s-save` and `/pa2s-resume` commands (`$` in Codex) are available too.

In your terminal, `pa2s help` lists maintenance commands, `pa2s status` checks
installation and project health without importing sessions, and
`pa2s update --dry-run` previews a preserving copy update. For older
installations and source-backed checkouts, see the
[maintenance guide](user-guide.md#8-commands-update-troubleshoot--uninstall).

To uninstall: `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/uninstall.sh | bash -s -- --yes` (`--dry-run` in place of `--yes` only lists what it would remove).
