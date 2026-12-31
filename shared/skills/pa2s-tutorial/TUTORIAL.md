# PA²S Step-by-Step Interactive Tutorial

Use this guide one lesson at a time. Each lesson takes 1–3 minutes and teaches
one real workflow inside the user's active coding agent.

## Menu

- **Lesson 0 — See what you have** (30s): check installed commands, skills, and client syntax.
- **Lesson 1 — Beat compaction with a fresh session**: hand off a full-context discussion with `pa2s-save` and `pa2s-resume` (zero session IDs).
- **Lesson 2 — Switch coding clients mid-task**: close Codex and pick up in `agy`, Claude Code, or OpenCode.
- **Lesson 3 — Ask about past decisions (`pa2s-recall`)**: search your local project history in plain language.
- **Lesson 4 — Harness-style docs & team memory (`doc-*`)**: `pa2s-init`, `doc-start`, fast path vs. reviewed plans, `doc-end` + `doc-critic`.
- **Lesson 5 — Dedicated roles & `/pa2s-models`**: `execute`, `debugger`, `verify`, `plan`, `reviewer`, offline budget switching, model refresh and session-model inheritance.
- **Lesson 6 — Make two agents talk**: exchange a question and answer on the board, then optionally try the dashboard or supervision.

---

## Lesson 0 — See what you have (30s)

**Goal:** Know which commands and skills are live in your current client.

**Try it now:** In your chat, ask:

```text
What PA²S skills are installed?
```

Type `$pa2s-` in Codex or `/pa2s-` in Claude Code, Antigravity CLI
and OpenCode. Try `pa2s-help` with your client's prefix to see available
actions. Inspect health with `pa2s-status` and available controls with
`pa2s-settings`. Both checks leave the installation unchanged. In Muse
Code, check `~/.agents/skills/` directly.

For terminal maintenance, `pa2s help` lists the available operations and
`pa2s status` checks local installation, hook and project health without
importing sessions. If the short command is unavailable, use
`~/.config/pa2s/pa2s status`. Follow any reported recovery action before
claiming a capability is ready.

**What to remember:**
- Codex invokes skills with `$name` (`$pa2s-save`, `$pa2s-resume`, `$doc-start`).
- Claude Code, `agy`, and OpenCode use `/name` (`/pa2s-save`, `/pa2s-resume`, `/doc-start`).
- Muse Code loads every kit skill in `~/.agents/skills/`. None has been tried there.

*Reply `next` (or `1`) for Lesson 1 if `--features memory` is installed — otherwise reply `4` for Lesson 4 (`doc-harness`) or `6` for Lesson 6 (`board`), or pick any lesson number.*

---

## Lesson 1 — Beat compaction with a fresh session (60s)

**Goal:** Hand off a long, full-context discussion to a brand-new session before auto-`compact` erases your decisions and constraints.

**Why you need it:** You have been going back and forth with your agent for an hour — refining requirements, rejecting bad ideas, locking in constraints — and the context window is nearly full. The agent finally gets what to build, but letting the next `compact` compress the conversation risks losing the exact nuance that matters.

**How it works:** *(Requires `--features memory`.)*
- `pa2s-save` writes a 7-field handoff (`Goal`, `Constraints`, `Decided`, `Rejected`, `State`, `Next`, `Ask`) in the session; indexing recorded messages runs separately at turn end via hooks or when `recall import` / `pa2s-resume` reads the session file (subject to complete import).
- `pa2s-resume` hands that distilled state (when recorded), subsequent operator messages, and the closing exchange to a clean session.

**Try it now:**
1. Pick a real task or constraint you are thinking about (or ask the agent to summarize your current repo goal without editing files).
2. Ask the agent `Save this progress so I can finish it in a fresh session.`
3. Open a fresh session (`/clear` in Claude Code, `/new` in Codex, or start a new session in `agy` / OpenCode).
4. Ask it to continue the earlier task, for example `Continue the earlier report-export work; honor the decision we made.` Replace the task description with the one from step 1.

**What just happened:** PA²S inspects candidate records for the requested earlier task before restoring the selected handoff, subsequent operator messages and the closing exchange. If the record is ambiguous or incomplete, the agent reports what it knows and any choice or recovery needed. You can also use the explicit `/pa2s-save` and `/pa2s-resume [ID-OR-NAME]` commands (`$` in Codex). Bare resume follows the project's existing recency rules and excludes the asking session on Claude Code, Codex and `agy`. OpenCode has no session-ID self-exclusion wired, and its handoff commands and routing have installed/fixture evidence only.

*Tell me how it went, or reply `next` for Lesson 2.*

---

## Lesson 2 — Switch coding clients mid-task

**Goal:** Start work in one tool, close it, and continue seamlessly in another. *(Requires `--features memory` on both clients; OpenCode `/pa2s-save`/`/pa2s-resume` remain fixture-verified only.)*

**Try it now:**
1. In **Codex**, ask `Save this progress so I can finish it in Claude Code.` Follow the saved handoff's next-client instructions, then close Codex.
2. Open **Claude Code** in the **same Git repository**. You can also choose Antigravity (`agy`) or OpenCode in step 1.
3. Ask to continue the earlier task by its description. The agent selects the matching recorded session without requiring an ID.

**Why it works:**
- PA²S indexes sessions from every supported client (`claude`, `codex`, `opencode`, `agy`) of a repository into **one local per-project store** on your machine (`~/.local/state/pa2s/memory/` by default; overridable via `XDG_STATE_HOME` / `PA2S_MEMORY_HOME` — on-demand `recall search` and `recall resume` refresh from supported readers within the import budget even when hooks are off).
- Explicit `$pa2s-save`, `/pa2s-save` and `/pa2s-resume` or `$pa2s-resume` remain available. Target a named or identified session with the explicit form. For a natural task-specific request, the agent uses the available recorded evidence and asks which session only if several match.

*Reply `next` for Lesson 3, or ask a question about switching clients.*

---

## Lesson 3 — Ask about past decisions (`pa2s-recall`)

**Goal:** Recover *why* something was decided or rejected days ago without scrolling transcripts.

**Try it now:**
Ask your agent in plain language:
```text
Use recall to find what we decided in our last session, including the constraints and rejected approaches.
```
A decision-only question uses search. The agent uses `recall` to search your local history across supported clients (`claude`, `codex`, `opencode`, `agy` — refreshing from supported readers within the import budget even when automatic hooks are off) for prompts, assistant answers, and handoffs.

**Privacy rule to keep clear:**
- **Private on your machine:** session transcripts, `recall` index, and local handoffs never enter Git.
- **Shared in Git:** only the briefs, plans, and `docs/active-context.md` you choose to commit go to teammates on `git push`.

*Reply `next` for Lesson 4.*

---

## Lesson 4 — Harness-style docs & team memory (`doc-*`)

**Goal:** Give the coding agent project documents to read before work, and checks for applicable closure.

**Why it matters:** Stale docs make coding agents hallucinate dead flags, miss constraints, and repeat solved mistakes. At the end of the work, `doc-check.py`, a script, checks links, metadata and structure, and `doc-critic`, a model, compares the documents affected by the work with the code.

When this project has the v9 harness and the client loads its managed root
`AGENTS.md` instructions, ask for the work itself. For example, in a project
with an existing report command:

```text
Add a command that exports the current project's report as JSON. Make sure it works and finish the work.
```

This complete substantial example passed on Claude Code 2.1.357 (Fable 5.2,
medium effort, interactive auto). Codex and `agy` have distinct limited-scope
results in the [runtime evidence](https://github.com/malemi/pa2s/blob/main/docs/harness-runtime-support.md#ordinary-task-evidence).
A model can still omit the workflow. Normal tool permissions can require input.

**Try it now (optional, in a test or working repo):**

```text
Set up this Git project with pa2s-init, then load its current state with doc-start.
```

In an empty directory, the agent asks for a repository name and consent to initialize Git and commit a README first. Setup creates the index, living snapshot, briefs and plans, then loads project
context. Use `pa2s status` to inspect setup. If instruction loading is uncertain
or the agent skips orientation, run `/doc-start` (`$doc-start` in Codex),
confirm it loaded the project instructions and then ask for the task. Explicit
`/pa2s-init` and `/doc-end` (`$pa2s-init` and `$doc-end` in Codex) remain
available for setup and applicable closure. Follow any reported version or
missing-workflow recovery before work.

In Muse Code, the skills can be requested by name. Native invocation has not
been tested there. Continue to Lesson 6 if using Muse.

**Two speeds of work:**

- **Fast path** (local, obvious, reversible fix): implement, run one real check, state doc impact.
- **Substantial change**: `brief` → fresh `reviewer` (`APPROVED`) → `execution plan` → fresh `reviewer` (`APPROVED`) → milestone approval → `/doc-end` (`$doc-end`) with `doc-critic` and a separate final review before baseline finalization.
- **Other scopes:** explanations, brief-only and review-only stay at the requested result. Documentation-only changes use documentation closure without a development review chain.

*Reply `next` for Lesson 5.*

---

## Lesson 5 — Dedicated roles & `/pa2s-models`

**Goal:** Check which roles and models your client uses.

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex and Antigravity CLI (`agy`) also include `plan` and inherit the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

**How roles split the work:**
- `execute` — carries out already-decided implementation work (`satisfice` policy).
- `debugger` — traces failing data function by function to the first divergence without editing product code.
- `verify` — runs independent truth and runtime checks.
- `plan` — turns an approved brief into a milestone plan (read-only).
- `reviewer` — judges briefs, plans, milestones, and final delivery.

**Try it now:** In your current chat, ask:

```text
Ask an independent reviewer to check this plan against my requirements. Tell me the verdict and any issues.
```

Give the agent a short plan of your own or the path to one. In OpenCode this
requires the optional `orchestration` feature.

If you want to inspect or change the models those roles use:

- On **Claude Code** or **OpenCode**, run `/pa2s-models` to inspect the active budget (`low`, `medium` default, or `high`), each client's selection date and automatic refresh status. Switch tiers offline with `/pa2s-models low|medium|high`.
- On a copy installation, `/pa2s-models refresh` selects current models using the free catalogue without an API key. Use `/pa2s-models auto on` if you want hourly freshness checks via cron, or `/pa2s-models auto off` to disable them. They are off by default.
- **Codex** and **Antigravity (`agy`)** role agents inherit your active session model and are not switched by `/pa2s-models`.

Restart OpenCode after changing tiers or refreshing models.

*Reply `next` for Lesson 6.*

---

## Lesson 6 — Make two agents talk

**Goal:** Get one running coding agent to investigate a question from another,
then bring you the answer through the shared board.

**Setup:** If `board` is not installed, show this opt-in installation command
and have the user run it in a normal terminal, then restart the clients.

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --features doc-harness,memory,board --yes
```

**Try it now:** This session is the lead. It asks, and another client answers.

1. Ask the user to open another client, for example Codex, in the same Git
   repository and to paste there:

   ```text
   Join the board. Answer the team's questions until the lead says we're done. You may share this project's code and findings with the team.
   ```

2. When that session is waiting, ask the user to type here a question about the
   project, for example:

   ```text
   Which test covers retry handling? Ask Codex on the board and show me its answer.
   ```

   Then use the `pa2s-board` skill as the lead. Ask the waiting session, collect its
   reply, tell it that the work is over, and show the user the answer.

Before step 1, tell the user that each session reads the other's messages and that
each client sends what it reads to its own model provider. With the last sentence
of the prompt they allow this for the project's code and findings. A client may
also ask them to allow the board command the first time. The answer to choose is
the one that always allows the command, not the one for this conversation only. In
Codex and Antigravity CLI it holds in all their projects, in Claude Code only in
this one. Board commands can also read messages from other projects and write
messages there. Codex may also ask in its own window before it sends a long answer.
The user's yes there sends it.

**Success:** The other session investigates and replies, this session shows the
answer, and the other session stops by itself. The agents handle the message IDs.
The wait itself uses no model tokens, but Codex calls its model about every five
minutes to look at it. If the repository lacks a retry test, the
answer can identify that gap. These two prompts pass on Linux with Claude Code
2.1.357 as the lead and Codex 0.180.0 as the helper, in a run with an earlier text of
the board skill and the first prompt without its last sentence.

**Optional next exercises (when requested):**

- **Coordinate two helpers through one lead:** ask the user to paste the first
  prompt into two other clients. Then the user types only here, for example:
  `What could break in this project? Ask Codex and Antigravity to work it out separately, each with its own method. If they disagree, find out why.`
- **Dashboard** (Linux, feature `dashboard`): ask your agent:
  `Open the PA²S dashboard.` The `pa2s-dashboard` skill checks credential-free status
  and returns the verified local URL if the dashboard is running. If stopped,
  run the exact start command it supplies in your own ordinary terminal. Enter
  the token displayed in that terminal directly in the browser login form. For
  a lost token, ask the agent for the recovery command and run it in your own
  terminal; restarting ends existing browser sessions. Never send the token to
  the agent. If the dashboard skill is missing for this client, even when the
  dashboard CLI is already installed, select `dashboard` for this client with
  the published installer, retain your desired features, and restart the client.
  See the [dashboard guide](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md).
- **Supervision** (experimental, Linux, feature `supervision`): in a separate
  Claude Code or Codex session, ask:

  ```text
  Use pa2s-supervise to follow my already-running Codex session fixing retry handling, with a ceiling of 50,000 tokens. Success means a verified fix and passing replay test. Show the authority preview before starting.
  ```

  Adapt the prompt to the user's real target, task and limits. If the feature
  is missing, show the installer with `--clients claude,codex` and
  `--features doc-harness,memory,board,dashboard,supervision --yes`.
  The [supervision guide](https://github.com/malemi/pa2s/blob/main/docs/supervision.md)
  covers the supported runtimes and spend units.
- **OpenCode**: `/pa2s-settings orchestrator` leads a project task within that client when
  the optional `orchestration` and `workers` features are installed.

*Ask whether the user received the answer, then close the lesson or explain
one optional exercise they requested.*

---

## Tutorial complete — where to go next

- **Full command & skill reference:** [commands](https://github.com/malemi/pa2s/blob/main/docs/commands.md)
- **End-to-end user guide:** [user-guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md)
- **Platform capability register:** [platforms](https://github.com/malemi/pa2s/blob/main/docs/platforms.md)
- Anytime you forget a command or capability, ask your agent what PA²S skills are installed, or say “I want to do a pa2s tutorial” again and name the lesson or topic you want.
