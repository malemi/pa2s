# PA²S Step-by-Step Interactive Tutorial

Use this guide one lesson at a time. Each lesson takes 1–3 minutes and teaches
one real workflow inside the user's active coding agent.

## Menu

- **Lesson 0 — See what you have** (30s): check installed commands, skills, and client syntax.
- **Lesson 1 — Beat compaction with a fresh session**: hand off a full-context discussion with `ai-new` and `ai-resume` (zero session IDs).
- **Lesson 2 — Switch coding clients mid-task**: close Codex and pick up in `agy`, Claude Code, or OpenCode.
- **Lesson 3 — Ask about past decisions (`recall`)**: search your local project history in plain language.
- **Lesson 4 — Harness-style docs & team memory (`doc-*`)**: `doc-create`, `doc-start`, fast path vs. reviewed plans, `doc-end` + `doc-critic`.
- **Lesson 5 — Dedicated roles & `/ai-budget`**: `execute`, `debugger`, `verify`, `plan`, `reviewer`, offline budget switching, model refresh and session-model inheritance.
- **Lesson 6 — Cross-runtime supervision, shared board & local dashboard**: one PM coordinating specialist harnesses (`board`, `dashboard`, `supervisor`, `/orchestrator`).

---

## Lesson 0 — See what you have (30s)

**Goal:** Know which commands and skills are live in your current client.

**Try it now:**
- On **Claude Code** or **OpenCode**, run `/ai-help`.
- On **Codex** or **Antigravity (`agy`)**, run `~/.config/pa2s/ai-help.sh` (or ask *"What PA²S skills are installed?"*).
- On **Muse Code**, ask *"What PA²S skills are installed in `~/.agents/skills`?"* directly (running `ai-help.sh` outside Claude Code, OpenCode, or `agy` defaults to Codex).

**What to remember:**
- Codex invokes skills with `$name` (`$ai-new`, `$ai-resume`, `$doc-start`).
- Claude Code, `agy`, and OpenCode use `/name` (`/ai-new`, `/ai-resume`, `/doc-start`; note `ai-help.sh`/`ai-tutorial.sh` are global scripts on Codex and `agy`).
- Muse Code loads every kit skill in `~/.agents/skills/`. None has been tried there.

*Reply `next` (or `1`) for Lesson 1 if `--features memory` is installed — otherwise reply `4` for Lesson 4 (`doc-harness`) or `6` for Lesson 6 (`board`), or pick any lesson number.*

---

## Lesson 1 — Beat compaction with a fresh session (60s)

**Goal:** Hand off a long, full-context discussion to a brand-new session before auto-`compact` erases your decisions and constraints.

**Why you need it:** You have been going back and forth with your agent for an hour — refining requirements, rejecting bad ideas, locking in constraints — and the context window is nearly full. The agent finally gets what to build, but letting the next `compact` compress the conversation risks losing the exact nuance that matters.

**How it works:** *(Requires `--features memory`.)*
- `ai-new` writes a 7-field handoff (`Goal`, `Constraints`, `Decided`, `Rejected`, `State`, `Next`, `Ask`) in the session; indexing recorded messages runs separately at turn end via hooks or when `recall import` / `ai-resume` reads the session file (subject to complete import).
- `ai-resume` hands that distilled state (when recorded), subsequent operator messages, and the closing exchange to a clean session.

**Try it now:**
1. Pick a real task or constraint you are thinking about (or ask the agent to summarize your current repo goal without editing files).
2. Run `/ai-new` (or `$ai-new` in Codex) to capture the 7-field handoff. *(On OpenCode, `/ai-new` and `/ai-resume` install with `memory` and pass fixture tests, and remain unverified with a real model.)*
3. Open a fresh session (`/clear` in Claude Code, `/new` in Codex, or start a new session in `agy` / OpenCode).
4. Run `/ai-resume` (or `$ai-resume` in Codex) **with no session ID** (or pass `<ID-OR-NAME>` to target a specific session).

**What just happened:** Without arguments, PA²S selected among the project's sessions automatically on Claude Code, Codex, and `agy` (excluding the asking session by ID and deprioritizing still-running Claude Code sessions when another candidate exists; OpenCode has no session-ID self-exclusion wired, so it can select its own session if already indexed), loaded the latest valid handoff (when recorded), subsequent operator messages, and the closing exchange, and started building in a clean context from `Next` when a valid checkpoint exists (or from the available operator messages and closing exchange when none exists).

*Tell me how it went, or reply `next` for Lesson 2.*

---

## Lesson 2 — Switch coding clients mid-task

**Goal:** Start work in one tool, close it, and continue seamlessly in another. *(Requires `--features memory` on both clients; OpenCode `/ai-new`/`/ai-resume` remain fixture-verified only.)*

**Try it now:**
1. In **Codex**, save your work with `$ai-new` and close Codex.
2. Open **Antigravity (`agy`)**, **Claude Code**, or **OpenCode** in the **same Git repository**.
3. Run `/ai-resume` (no ID needed).

**Why it works:**
- PA²S indexes sessions from every supported client (`claude`, `codex`, `opencode`, `agy`) of a repository into **one local per-project store** on your machine (`~/.local/state/pa2s/memory/` by default; overridable via `XDG_STATE_HOME` / `MRCALL_KIT_MEMORY_HOME` — on-demand `recall search` and `recall resume` refresh from supported readers within the import budget even when hooks are off).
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
Your agent uses `recall` to search your local history across supported clients (`claude`, `codex`, `opencode`, `agy` — refreshing from supported readers within the import budget even when automatic hooks are off) for prompts, assistant answers, and handoffs.

**Privacy rule to keep clear:**
- **Private on your machine:** session transcripts, `recall` index, and local handoffs never enter Git.
- **Shared in Git:** only the briefs, plans, and `docs/active-context.md` you choose to commit go to teammates on `git push`.

*Reply `next` for Lesson 4.*

---

## Lesson 4 — Harness-style docs & team memory (`doc-*`)

**Goal:** Give every agent documents to read before the work, and check them after it.

**Why it matters:** Stale docs make coding agents hallucinate dead flags, miss constraints, and repeat solved mistakes. At the end of the work, `doc-check.py`, a script, checks links, metadata and structure, and `doc-critic`, a model, compares the documents affected by the work with the code.

**Try it now (optional, in a test or working repo):**
- **Claude Code / `agy` / OpenCode / Codex:** run `/doc-create` and `/doc-start` (`$doc-create` and `$doc-start` in Codex) to bootstrap `AGENTS.md`, `docs/README.md`, `docs/active-context.md`, `docs/briefs/`, and `docs/execution-plans/`, then load them.
- **Muse Code (`muse`):** ask for the same skills by name (`doc-create`, `doc-start`), then reply `6` for Lesson 6 (`board`).
- **Two speeds of work:**
  - **Fast path** (local, obvious, reversible fix): implement, run one real check, state doc impact.
  - **Substantial change**: `brief` → fresh `reviewer` (`APPROVED`) → `execution plan` → fresh `reviewer` (`APPROVED`) → milestone checks → `/doc-end` (`$doc-end`) + `doc-critic`.

*Reply `next` for Lesson 5.*

---

## Lesson 5 — Dedicated roles & `/ai-budget`

**Goal:** Check which roles and models your client uses.

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex and Antigravity CLI (`agy`) also include `plan` and inherit the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

**How roles split the work:**
- `execute` — carries out already-decided implementation work (`satisfice` policy).
- `debugger` — traces failing data function by function to the first divergence without editing product code.
- `verify` — runs independent truth and runtime checks.
- `plan` — turns an approved brief into a milestone plan (read-only).
- `reviewer` — judges briefs, plans, milestones, and final delivery.

**Try it now:**
- On **Claude Code** or **OpenCode**, run `/ai-budget` (or `python3 ~/.config/pa2s/ai-budget.py`) to inspect the active budget (`low`, `medium` default, or `high`), each client's selection date and automatic refresh status. Switch tiers offline with `/ai-budget low|medium|high`.
- On a copy installation, `/ai-budget refresh` selects current models using the free catalogue without an API key. Use `/ai-budget auto on` if you want hourly freshness checks via cron, or `/ai-budget auto off` to disable them. They are off by default.
- **Codex** and **Antigravity (`agy`)** role agents inherit your active session model and are not switched by `/ai-budget`.

Restart OpenCode after changing tiers or refreshing models.

*Reply `next` for Lesson 6.*

---

## Lesson 6 — Cross-runtime supervision, shared board & local dashboard

**Goal:** Coordinate parallel specialist agents across your preferred harnesses with a dedicated supervisor for each project, and monitor everything from one local control room.

**The big picture:** Imagine working in **Codex** and bringing in an **Anthropic Claude** session for an independent review under one PM lead, while **OpenCode**, **`agy`**, and **Muse Code** share coordination state via the local board.

**Three building blocks:**
1. **Shared local `board`** (opt-in feature `board`):
   Every client (`claude`, `codex`, `agy`, `opencode`, `muse`) can post attributed notes, record scope claims, link handoffs, and raise or lift `HOLD` / `VETO` gates in an owner-only local SQLite store.
2. **Local operator dashboard (`127.0.0.1`)** (opt-in feature `dashboard`, Linux, dormant by default):
   Run `~/.config/pa2s/dashboard start` from your terminal for an ephemeral-token browser control room showing `recall` handoffs and the live `board` feed. The dashboard alone can read existing supervision tasks and recorded spend. Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature.
3. **PM supervisor vs. in-session orchestrator:**
   - **`supervisor`** (experimental, Linux-only, feature `supervision`): checks progress and board vetoes over running Claude Code and Codex sessions. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.
   - **`/orchestrator`** (OpenCode only): an in-session lead writing plans directly and delegating to `execute` (when `workers` is installed), `verify` and `debugger` (from `doc-harness` or `workers`), `reviewer`, `explore`, `general`, and `scout` inside one OpenCode workspace.

**If `board` or `dashboard` is not installed yet:**
```bash
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --features doc-harness,memory,board,dashboard --yes
```
*(Add `,supervision` to `--features` with `--clients claude,codex` to include the Linux-only cross-runtime `supervisor` over Claude Code and Codex; passing `--features` replaces the default set unless `doc-harness,memory` are included.)*

**Try two repositories in one dashboard**

Use four already-running root chats. In `~/src/api`, ask a Claude Code
supervisor to oversee a Codex target fixing a failing API test. In
`~/src/web`, ask a different Codex supervisor to oversee a different Claude
Code target updating a form. Give each supervisor its own target UUID,
token ceiling and supervision state directory (`~/.local/state/api-sup`
and `~/.local/state/web-sup`, respectively). Both use the same account
ledger for target claims. Separate directories organize tasks without
isolating access.

Start one dashboard for both sets of tasks. It opens no client chats.

```bash
~/.config/pa2s/dashboard start \
  --supervision-state-dir "$HOME/.local/state/api-sup" \
  --supervision-state-dir "$HOME/.local/state/web-sup"
```

Open the printed URL and sign in with the startup token. The combined
overview refreshes about every five seconds. **Project Root** sets the
destination of a board post. Both projects remain visible.

---

## Tutorial complete — where to go next

- **Full command & skill reference:** [commands](https://github.com/malemi/pa2s/blob/main/docs/commands.md)
- **End-to-end user guide:** [user-guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md)
- **Platform capability register:** [platforms](https://github.com/malemi/pa2s/blob/main/docs/platforms.md)
- Anytime you forget a command or capability inside a session, run `/ai-help` on Claude Code or OpenCode, `~/.config/pa2s/ai-help.sh` on Codex or `agy`, or ask *"I want to do a pa2s tutorial"* again and jump straight to any lesson number (`0`–`6`).
