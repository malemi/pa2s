<div align="center">

<img src="docs/assets/pa2s-hero.svg" alt="PA²S — Persistent Agents Across Sessions: Your agent forgot. We didn't." width="100%" />

<p align="center">
  <a href="https://pa2s.marioalemi.com/"><img src="docs/assets/pa2s-cta-site.svg" alt="Explore pa2s live interactive site" width="300" height="78" /></a>
  <a href="#install"><img src="docs/assets/pa2s-cta-install.svg" alt="One-line install with curl | sh" width="300" height="78" /></a>
  <a href="#play-2-just-ask-for-the-guided-tutorial"><img src="docs/assets/pa2s-cta-tutorial.svg" alt="Play guided interactive tutorial" width="300" height="78" /></a>
</p>

<p>
  <a href="https://pa2s.marioalemi.com/"><img src="https://img.shields.io/badge/LIVE_WEBSITE-pa2s_Site-153dee?style=for-the-badge" alt="Live Website" /></a>
  <a href="#install"><img src="https://img.shields.io/badge/install-curl_%7C_sh-ed3426?style=for-the-badge" alt="Install with curl | sh" /></a>
  <a href="https://github.com/malemi/pa2s/blob/main/docs/platforms.md"><img src="https://img.shields.io/badge/Claude_Code-ready-153dee?style=for-the-badge" alt="Claude Code" /></a>
  <a href="https://github.com/malemi/pa2s/blob/main/docs/platforms.md"><img src="https://img.shields.io/badge/Codex-ready-131313?style=for-the-badge" alt="Codex" /></a>
  <a href="https://github.com/malemi/pa2s/blob/main/docs/platforms.md"><img src="https://img.shields.io/badge/Antigravity_agy-ready-1e9b6c?style=for-the-badge" alt="Antigravity (agy)" /></a>
  <a href="https://github.com/malemi/pa2s/blob/main/docs/platforms.md"><img src="https://img.shields.io/badge/OpenCode-ready-ffe142?style=for-the-badge" alt="OpenCode" /></a>
  <a href="https://github.com/malemi/pa2s/blob/main/docs/platforms.md"><img src="https://img.shields.io/badge/Muse_Code-skills-131313?style=for-the-badge" alt="Muse Code (skills)" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-131313?style=for-the-badge" alt="MIT License" /></a>
</p>

**[Live Site ↗](https://pa2s.marioalemi.com/)** · **[Install](#install)** · **[Quick Start](#quick-start--play-with-it-in-60-seconds)** · **[Harness Docs](#harness-style-docs--why-your-agent-needs-them)** · **[Supervision & Board](#cross-runtime-supervision--claude-code-and-codex)** · **[Interactive Tutorial](#play-2-just-ask-for-the-guided-tutorial)** · **[Command Reference](https://github.com/malemi/pa2s/blob/main/docs/commands.md)** · **[User Guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md)**

</div>

**pa2s (Persistent Agents Across Sessions)** helps you save decisions before switching sessions, review project documentation against code, and coordinate work on your machine. Claude Code, Codex, Antigravity (`agy`) and OpenCode share local handoffs. Muse Code can join them on the optional board. Experimental supervision connects running Claude Code and Codex sessions on Linux.

<div align="center">
  <img src="docs/assets/pa2s-pillars.svg" alt="PA²S Three Pillars: 01 Session Continuity, 02 Harness-Style Docs, 03 Multi-Client Coordination" width="100%" />
</div>

---

## Install

Run one command in your terminal (no `sudo`, automatic backups of any replaced files):

```bash
curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | sh
```

The installer detects **Claude Code**, **Codex**, **OpenCode**, and **Antigravity (`agy`)** on your machine (and populates `~/.agents/skills/` when **Codex** is selected, where **Muse Code** also discovers shared skills), copies workflows, skills, and role definitions into your user config, and asks if you also want automatic turn-end hooks.

- **Works immediately:** `/ai-new`, `/ai-resume` (Claude Code, `agy`, OpenCode¹), `$ai-new`, `$ai-resume` (Codex), `recall` (skill on Claude Code / `agy`, `$recall` in Codex, `/recall` in OpenCode), `/doc-*` (`$doc-*` in Codex), `/ai-budget` (Claude Code / OpenCode), and `"I want to do a pa2s tutorial"` work out of the box with zero background daemons.
- **Optional automatic hooks** keep your local store current and restore context after compaction. Run `python3 ~/.config/mrcall-ai-kit/recall on` or `recall on codex` for Codex. Trust each Codex hook in `/hooks` and renew trust after definition changes. In repositories without `docs/.doc-profile`, initialize the store first with `recall import`, `recall status` or `/ai-resume`. Only `ai-new` asks the agent to write a handoff.

> Installed kit files live under `~/.config/mrcall-ai-kit/` and local private state defaults to `~/.local/state/mrcall-ai-kit/` (overridable via `XDG_STATE_HOME`, `MRCALL_KIT_MEMORY_HOME`, and `MRCALL_KIT_BOARD_HOME`).

<details>
<summary><strong>Flags, shared board &amp; dashboard, Git checkout, and uninstall</strong></summary>

Pass flags after `sh -s --`:

```bash
# Non-interactive install across all four supported clients with automatic hooks enabled (omit --clients to auto-detect)
curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | \
  sh -s -- --clients all --activate-memory --yes

# Include the opt-in shared local board and 127.0.0.1 operator dashboard
curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | \
  sh -s -- --features doc-harness,memory,board,dashboard --yes

# Preview without writing anything (downloads and removes a temporary archive)
curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | \
  sh -s -- --dry-run
```

Useful flags: `--clients claude|codex|opencode|agy|both|all`, `--features LIST` (default `doc-harness,memory`; add `board`, `dashboard`, `supervision`, `orchestration`, `workers`, `router`, etc.), `--activate-memory`, `--no-activate-memory`, `--ref TAG`, `--yes`, `--dry-run`. On a fresh install, passing `--yes` alone or `--no-activate-memory` keeps hooks dormant; on a reinstall, existing active registrations stay active (use `python3 ~/.config/mrcall-ai-kit/recall off` to disable them).

**From a local Git checkout:** run `./install.sh --help` (supports `--mode symlink` for development).

**Uninstall anytime:**

```bash
curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/uninstall.sh | bash -s -- --yes
```

Pass `--dry-run` instead of `--yes` to preview what would be removed without deleting anything.

</details>

---

## Quick Start — Play with it in 60 seconds

<div align="center">
  <img src="docs/assets/pa2s-flow.svg" alt="01 Save handoff with /ai-new or $ai-new, 02 Close one agent and open another, 03 Resume cleanly with /ai-resume or $ai-resume" width="100%" />
</div>

### Play 1: Fresh context before `compact` — or switch clients

Picture this: you got carried away discussing a feature with your agent for an hour — refining requirements, ruling out dead ends, locking down constraints — and the context window is nearly full. Now the agent finally understands what to build, **but you know the next auto-`compact` is about to hit and silently flatten an hour of decisions.**

Instead of gambling on compaction — or re-explaining everything — hand off to a clean session (same client or a different one) with **zero session IDs to copy**:

1. **Save the handoff:** run `/ai-new` (or `$ai-new` in Codex). The agent analyzes what you wanted into a 7-field handoff (`Goal`, `Constraints`, `Decided`, `Rejected`, `State`, `Next`, `Ask`), while PA²S indexes recorded prompts and answers locally as reference (subject to complete session import).
2. **Reset — or switch tools:** open a fresh session (`/clear` / `/new`), or close **Codex** and open **Antigravity (`agy`)**, **Claude Code**, or **OpenCode** in the **same Git repository**.
3. **Start building with a clean window:** run `/ai-resume` (or `$ai-resume`). The brand-new session loads the latest valid handoff (when recorded), selected operator messages, and closing exchange from the shared local store and picks up from `Next` (or the operator's last requests when no valid handoff exists).

| Step | Claude Code | Codex | Antigravity (`agy`) | OpenCode¹ |
|---|---|---|---|---|
| **1. Save handoff** | `/ai-new` | `$ai-new` | `/ai-new` | `/ai-new` |
| **2. Fresh context / switch** | `/clear` or close | `/new` or close | New session or close | New session or close |
| **3. Resume from `Next`** | `/ai-resume` | `$ai-resume` | `/ai-resume` | `/ai-resume` |

### Play 2: Just ask for the guided tutorial

Prefer an interactive walkthrough inside your agent? Open **Claude Code**, **Codex**, **Antigravity (`agy`)**, **OpenCode**, or **Muse Code** and say:

```text
I want to do a pa2s tutorial
```

That triggers the [`pa2s-tutorial`](https://github.com/malemi/pa2s/blob/main/shared/skills/pa2s-tutorial/SKILL.md) skill and guides you one short lesson at a time through handoffs, client switching, `recall`, repo docs, `/ai-budget`, and the shared board (on **Muse Code**, it focuses on the shared skills installed in `~/.agents/skills/`). Want to jump straight to one chapter? Name the topic or lesson — for example, `"I want to do a pa2s tutorial on harness docs"`.

*(¹ OpenCode `/ai-new` and `/ai-resume` install with `memory` and pass fixture tests, and are not yet verified with a real model.)*

---

## Harness-Style Docs — Why Your Agent Needs Them

Coding agents break down when they rely on stale Markdown or jump straight into editing without alignment. Harness-style docs turn `docs/` into a **living, checked operating system for agents**, not a graveyard of outdated prose:

<div align="center">
  <img src="docs/assets/pa2s-harness.svg" alt="Harness-style docs loop: /doc-create, /doc-start, brief/review/plan/build, /doc-end + doc-critic" width="100%" />
</div>

*(Use `$doc-create`, `$doc-start`, `$doc-end` in Codex.)*

- **High-signal context without bloat:** a thin root `AGENTS.md` index plus a living snapshot (`docs/active-context.md`) give every fresh session — and every teammate on `git pull` — current truth instead of flooding the context window with stale history.
- **Catch bad framing before writing code:** substantial work goes through a written brief and milestone plan checked by an independent `reviewer` (pinned under `/ai-budget` on Claude Code and OpenCode, or inheriting the session model on Codex and `agy`), while small reversible fixes stay on a lightweight fast path.
- **Docs verified against real code:** at closure, `doc-check.py` enforces mechanical integrity and a fresh `doc-critic` audits doc claims against actual source files — catching dead code documented as live and insisting on real-user checks before advancing the baseline.
- **Tool-agnostic team memory:** plain Markdown in Git can be read by Claude Code, Codex, OpenCode, `agy`, and `muse`.

[Read the full Documentation Harness contract](https://github.com/malemi/pa2s/blob/main/docs/documentation-harness.md).

---

## Cross-Runtime Supervision — Claude Code and Codex

Working in **Codex** and want an **Anthropic Claude** session for an independent review — or want to run parallel specialist agents across **Claude Code** and **Codex** under **one project manager**, while **OpenCode**, **`agy`**, and **Muse Code** share state through the local board?

PA²S connects heterogeneous agents through three decoupled layers on your machine:

<div align="center">
  <img src="docs/assets/pa2s-supervision.svg" alt="Cross-runtime supervision architecture: One PM Supervisor + 127.0.0.1 UI, Shared Local Board, and 5 coding clients" width="100%" />
</div>

- **Shared local `board` (`--features board`):** an owner-only SQLite blackboard where **Claude Code**, **Codex**, **`agy`**, **OpenCode**, and **Muse Code** post attributed updates, record scope claims, link handoffs, and raise or lift `HOLD` / `VETO` gates.
- **Cross-runtime `supervisor` (`--features supervision`, experimental Linux-only):** checks progress and board vetoes over already-running Claude Code and Codex sessions. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.
- **Local `127.0.0.1` control room (`--features dashboard`):** an opt-in, ephemeral-token browser dashboard unifying `recall` handoffs and the live `board` feed. The dashboard alone can read existing supervision tasks and recorded spend. Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature. *(Need an in-session lead inside one workspace instead? OpenCode ships **`/orchestrator`**.)*

See [`docs/board-and-dashboard.md`](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md) and [`docs/supervision.md`](https://github.com/malemi/pa2s/blob/main/docs/supervision.md).

---

## What’s inside pa2s

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>01 · Private Memory + Shared Git</strong><br /><br />
      Session transcripts, <code>recall</code>, and the local <code>board</code> stay private on your machine (indexed per project; never pushed). Briefs, execution plans, and <code>docs/active-context.md</code> live in Git so teammates pull reviewed project reality on <code>git pull</code>.
    </td>
    <td width="50%" valign="top">
      <strong>02 · Pre-rendered Role Agents &amp; <code>/ai-budget</code></strong><br /><br />
      Specialized roles (<code>execute</code>, <code>debugger</code>, <code>verify</code>, <code>plan</code>, <code>reviewer</code>) follow one canonical policy (<code>shared/roles/requirements.json</code>) and pre-rendered budget tiers (<code>low</code>, <code>medium</code>, <code>high</code>). Budget tiers select models on Claude Code and OpenCode (switch offline via <code>/ai-budget</code>), while Codex and <code>agy</code> roles inherit the session model.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>03 · In-Session <code>/orchestrator</code> &amp; Extra Workflows</strong><br /><br />
      Write plans directly and delegate to <code>execute</code> (with <code>--features workers</code>), <code>verify</code> and <code>debugger</code> (with <code>doc-harness</code> or <code>workers</code>), <code>reviewer</code>, <code>explore</code>, <code>general</code>, and <code>scout</code> inside OpenCode via <code>/orchestrator</code>, or reach for <code>ai-update-features</code>, <code>test-prune</code>, <code>nr</code>, <code>av</code>, <code>sc</code>, and <code>/router</code> across supported clients.
    </td>
    <td width="50%" valign="top">
      <strong>04 · Zero Lock-In &amp; Clean Uninstall</strong><br /><br />
      Plain Markdown in Git, local-only state defaulting to <code>~/.local/state/mrcall-ai-kit/</code> (overridable via <code>XDG_STATE_HOME</code> / <code>MRCALL_KIT_*_HOME</code>), and manifest-tracked uninstallation that removes kit files without touching your foreign configs or local history.
    </td>
  </tr>
</table>

---

## Command Reference (at a glance)

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex and `agy` also include `plan` and inherit the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

| Category | Commands & Skills | Purpose |
|---|---|---|
| **Continuity & memory** | `/ai-new`, `/ai-resume`, `recall` (`$...` in Codex) | Save 7-field handoffs, resume another project session without an ID (or pass ID/name; deprioritizes still-running Claude sessions; uses `Next` when a valid checkpoint exists), search local history naturally. |
| **Tutorial & discovery** | `pa2s-tutorial`, `/ai-help`, `/ai-tutorial` | Interactive `"I want to do a pa2s tutorial"` walkthrough; `/ai-help` & `/ai-tutorial` (Claude/OpenCode) or `~/.config/mrcall-ai-kit/ai-{help,tutorial}.sh` (Codex/`agy`). |
| **Repo workflow** | `doc-create`, `doc-start`, `doc-end`, `doc-critic` | Bootstrap `docs/`, load reality at startup, audit claims against code, advance baseline. |
| **Roles & budgets** | `execute`, `debugger`, `verify`, `plan`, `reviewer`, `/ai-budget` | Specialized agents + offline `/ai-budget [low\|medium\|high]` switcher for Claude Code & OpenCode (Codex & `agy` roles inherit the session model). |
| **Collaboration** | `board`, local `127.0.0.1` dashboard, `/orchestrator` *(OpenCode)*, `supervisor` *(experimental)* | Shared local claims & `HOLD`/`VETO` (`--features board`), browser control room (`--features dashboard`), in-session lead vs. external watcher. |
| **Catalogs & extras** | `ai-update-features`, `test-prune`, `nr`, `av`, `sc`, `/router`, `scope-guard`, `verification-warnings`, `/migrate-check` | Feature catalogs from Git, test pruning, fast overrides, Claude router, edit/receipt guards. |

See the [**Complete Command & Skill Reference**](https://github.com/malemi/pa2s/blob/main/docs/commands.md) for exact per-client syntax and feature flags.

---

## Platforms

| Platform | Install target | Continuity & recall | Roles, board & orchestration |
|---|---|---|---|
| **Claude Code** | `get.sh --clients claude` | `/ai-new`, `/ai-resume`, `recall` skill, lifecycle hooks | `/doc-*`, `doc-critic`, `/ai-budget` roles, `board`, `supervisor`, `/router` |
| **Codex** | `get.sh --clients codex` | `$ai-new`, `$ai-resume`, `$recall`, hooks via `/hooks` trust | `$doc-*`, `$doc-critic`, session-model TOML roles, `board`, `supervisor` |
| **Antigravity (`agy`)** | `get.sh --clients agy` | `/ai-new`, `/ai-resume`, `/recall`, flat `PreInvocation`/`Stop` hooks | `/doc-*`, `doc-critic`, session-model Markdown roles, `board`, `pa2s-tutorial` |
| **OpenCode** | `get.sh --clients opencode` | `/ai-new`, `/ai-resume`, `/recall`¹, `mrcall-memory.ts` plugin | `/doc-*`, `doc-critic`, `/ai-budget` roles, `board`, `/orchestrator`, `/migrate-check` |
| **Muse Code (`muse`)** | Discovers `~/.agents/skills` | — | Shared skills (`pa2s-tutorial`, `board`, `doc-critic`, `test-prune`, `ai-update-features`) |

Hooks and runtime capabilities differ by client; see [`docs/platforms.md`](https://github.com/malemi/pa2s/blob/main/docs/platforms.md) for measured boundaries.

---

## Deep dives

- [**Complete Command Reference**](https://github.com/malemi/pa2s/blob/main/docs/commands.md) · [**Interactive Tutorial Skill**](https://github.com/malemi/pa2s/blob/main/shared/skills/pa2s-tutorial/SKILL.md)
- [**User Guide**](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md) — installation, switching clients, roles, budgets, board, dashboard, and uninstall.
- [**Shared Board & Dashboard**](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md) — opt-in cross-client local coordination board (`--features board`) and loopback `127.0.0.1` operator dashboard (`--features dashboard`).
- [**PA²S Visual Tour**](https://github.com/malemi/pa2s/blob/main/docs/pa2s.md) — follow a multi-session bug fix across clients from discovery to ship.
- [**Platform Support Register**](https://github.com/malemi/pa2s/blob/main/docs/platforms.md) · [**Session Memory**](https://github.com/malemi/pa2s/blob/main/docs/memory.md) · [**Persistent Supervision**](https://github.com/malemi/pa2s/blob/main/docs/supervision.md) · [**Documentation Harness**](https://github.com/malemi/pa2s/blob/main/docs/documentation-harness.md) · [**Runtime Support**](https://github.com/malemi/pa2s/blob/main/docs/harness-runtime-support.md)
- [**Documentation Index**](https://github.com/malemi/pa2s/blob/main/docs/README.md) · [**Repository Layout**](https://github.com/malemi/pa2s/blob/main/AGENTS.md) · [**Changelog**](https://github.com/malemi/pa2s/blob/main/CHANGELOG.md)

## License

MIT — use it, fork it, improve it.
