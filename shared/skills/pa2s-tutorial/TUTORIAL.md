# PA²S Step-by-Step Interactive Tutorial

Use this guide one lesson at a time. Each lesson takes 1–3 minutes and teaches
one real workflow inside the user's active coding agent.

## Menu

- **Lesson 0 — See what you have** (30s): check installed commands, skills, and client syntax.
- **Lesson 1 — Beat compaction with a fresh session**: hand off a full-context discussion with `ai-new` and `ai-resume` (zero session IDs).
- **Lesson 2 — Switch coding clients mid-task**: close Codex and pick up in Claude Code or OpenCode.
- **Lesson 3 — Ask about past decisions (`recall`)**: search your local project history in plain language.
- **Lesson 4 — Harness-style docs & team memory (`doc-*`)**: `doc-create`, `doc-start`, fast path vs. reviewed plans, `doc-end` + `doc-critic`.
- **Lesson 5 — Dedicated roles & `/ai-budget`**: `execute`, `debugger`, `verify`, `plan`, `reviewer`, and offline budget tiers.
- **Lesson 6 — Cross-runtime supervision, shared board & local dashboard**: one PM coordinating specialist harnesses (`board`, `dashboard`, `supervisor`, `/orchestrator`).

---

## Lesson 0 — See what you have (30s)

**Goal:** Know which commands and skills are live in your current client.

**Try it now:**
- On **Claude Code** or **OpenCode**, run `/ai-help`.
- On **Codex**, **Antigravity (`agy`)**, or **Muse Code**, ask *"What PA²S skills are installed in `~/.agents/skills`?"* (or run `/ai-help` from Claude Code or OpenCode).

**What to remember:**
- Codex invokes skills with `$name` (`$ai-new`, `$ai-resume`, `$doc-start`).
- Claude Code and OpenCode use `/name` (`/ai-new`, `/ai-resume`, `/doc-start`).
- Antigravity (`agy`) and Muse Code discover shared skills from `~/.agents/skills/` (`pa2s-tutorial`, `board`, `doc-critic`, `test-prune`, `ai-update-features`).

*Reply `next` (or `1`) for Lesson 1, or pick any lesson number.*

---

## Lesson 1 — Beat compaction with a fresh session (60s)

**Goal:** Hand off a long, full-context discussion to a brand-new session before auto-`compact` erases your decisions and constraints.

**Why you need it:** You have been going back and forth with your agent for an hour — refining requirements, rejecting bad ideas, locking in constraints — and the context window is nearly full. The agent finally gets what to build, but letting the next `compact` compress the conversation risks losing the exact nuance that matters.

**How it works:**
- `ai-new` analyzes the conversation and writes a 7-field handoff (`Goal`, `Constraints`, `Decided`, `Rejected`, `State`, `Next`, `Ask`), while PA²S indexes available prompts and answers locally as reference.
- `ai-resume` hands that distilled state plus your recorded decisions straight to a clean session.

**Try it now:**
1. Pick a real task or constraint you are thinking about (or ask the agent to summarize your current repo goal without editing files).
2. Run `/ai-new` (or `$ai-new` in Codex) to capture the 7-field handoff.
3. Open a fresh session (`/clear` in Claude Code, `/new` in Codex, or start a new session in OpenCode).
4. Run `/ai-resume` (or `$ai-resume` in Codex) **with no session ID**.

**What just happened:** PA²S found the project's latest other session automatically, loaded your handoff and verbatim closing exchange, and started building in a clean context straight from `Next`.

*Tell me how it went, or reply `next` for Lesson 2.*

---

## Lesson 2 — Switch coding clients mid-task

**Goal:** Start work in one tool, close it, and continue seamlessly in another.

**Try it now:**
1. In **Codex**, save your work with `$ai-new` and close Codex.
2. Open **Claude Code** or **OpenCode** in the **same Git repository**.
3. Run `/ai-resume` (no ID needed).

The OpenCode handoff commands have been tested with a fixture provider only.

**Why it works:**
- PA²S indexes sessions from every enabled client of a repository into **one local per-project store** on your machine (`~/.local/state/mrcall-ai-kit/memory/`).
- Want to target a specific older session instead of the latest? Pass an 8+ character ID prefix or a session name: `/ai-resume <ID-OR-NAME>`.

*Reply `next` for Lesson 3, or ask a question about switching clients.*

---

## Lesson 3 — Ask about past decisions (`recall`)

**Goal:** Recover *why* something was decided or rejected days ago without scrolling transcripts.

**Try it now:**
Ask your agent in plain language:
```text
What constraints did I set in our last session, and what approaches did we rule out?
```
Your agent uses `recall` to search your local history across enabled clients (prompts, assistant answers, and handoffs).

**Privacy rule to keep clear:**
- **Private on your machine:** session transcripts, `recall` index, and local handoffs never enter Git.
- **Shared in Git:** only the briefs, plans, and `docs/active-context.md` you choose to commit go to teammates on `git push`.

*Reply `next` for Lesson 4.*

---

## Lesson 4 — Harness-style docs & team memory (`doc-*`)

**Goal:** Keep every agent grounded in verified code reality instead of stale Markdown.

**Why it matters:** Stale docs make coding agents hallucinate dead flags, miss constraints, and repeat solved mistakes. Harness-style docs turn `AGENTS.md`, `docs/active-context.md`, briefs, and execution plans into a checked operating loop.

**Try it now (optional, in a test or working repo):**
- Run `/doc-create` (`$doc-create` in Codex) to bootstrap `AGENTS.md`, `docs/README.md`, `docs/active-context.md`, `docs/briefs/`, and `docs/execution-plans/`.
- At the start of future sessions, run `/doc-start` (`$doc-start`) so the agent loads repo reality, checks mechanical doc drift, and surfaces open requests.
- **Two speeds of work:**
  - **Fast path** (local, obvious, reversible fix): implement, run one real check, state doc impact.
  - **Substantial change**: `brief` → fresh `reviewer` (`APPROVED`) → `execution plan` → fresh `reviewer` (`APPROVED`) → milestone checks → `/doc-end` (`$doc-end`) + `doc-critic`.

*Reply `next` for Lesson 5.*

---

## Lesson 5 — Dedicated roles & `/ai-budget`

**Goal:** Check which roles and models your client uses.

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex also includes `plan` and inherits the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

**How roles split the work:**
- `execute` — carries out already-decided implementation work (`satisfice` policy).
- `debugger` — traces failing data function by function to the first divergence without editing product code.
- `verify` — runs independent truth and runtime checks.
- `plan` — turns an approved brief into a milestone plan (read-only).
- `reviewer` — judges briefs, plans, milestones, and final delivery.

**Try it now:**
- On **Claude Code** or **OpenCode**, run `/ai-budget` to inspect the active budget (`low`, `medium` default, or `high`) and each role's pre-rendered model.
- Switch budgets offline anytime with `/ai-budget low|medium|high` (Codex roles inherit the session model and are not switched by `/ai-budget`).

Restart OpenCode after changing tiers.

*Reply `next` for Lesson 6.*

---

## Lesson 6 — Cross-runtime supervision, shared board & local dashboard

**Goal:** Coordinate parallel specialist agents across your preferred harnesses under **one project-manager supervisor**, and monitor everything from one local control room.

**The big picture:** Imagine working in **Codex** and bringing in an **Anthropic Claude** session for an independent review under one PM lead, while **OpenCode**, **`agy`**, and **Muse Code** share coordination state via the local board.

**Three building blocks:**
1. **Shared local `board`** (opt-in feature `board`):
   Every client (`claude`, `codex`, `agy`, `opencode`, `muse`) can post attributed notes, record scope claims, link handoffs, and raise or lift `HOLD` / `VETO` gates in an owner-only local SQLite store.
2. **Local operator dashboard (`127.0.0.1`)** (opt-in feature `dashboard`, dormant by default):
   Start it from your terminal for an ephemeral-token browser control room showing `recall` handoffs and the live `board` feed. The dashboard alone can read existing supervision tasks and recorded spend. Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature.
3. **PM supervisor vs. in-session orchestrator:**
   - **`supervisor`** (experimental, Linux-only, feature `supervision`): checks progress and board vetoes over running Claude Code and Codex sessions. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.
   - **`/orchestrator`** (OpenCode with `orchestration,workers`): an in-session lead driving `build`, `plan`, `execute`, `verify`, `debugger`, and `reviewer` inside one OpenCode workspace.

**If `board` or `dashboard` is not installed yet:**
```bash
curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | \
  sh -s -- --features doc-harness,memory,board,dashboard --yes
```
*(Add `,supervision` to `--features` to include the cross-runtime `supervisor`.)*

---

## Tutorial complete — where to go next

- **Full command & skill reference:** [commands](https://github.com/malemi/pa2s/blob/main/docs/commands.md)
- **End-to-end user guide:** [user-guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md)
- **Platform capability register:** [platforms](https://github.com/malemi/pa2s/blob/main/docs/platforms.md)
- Anytime you forget a command or capability inside a session, run `/ai-help` on Claude Code or OpenCode, or ask *"I want to do a pa2s tutorial"* again and jump straight to any lesson number (`0`–`6`).
