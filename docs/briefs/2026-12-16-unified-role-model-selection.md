# Unified dynamic role model-selection policy across all clients

## Intent

Replace frozen, build-time `{low,medium,high}` agent snapshots with **dynamic
runtime model resolution backed by OpenRouter's dedicated endpoints**
(`GET https://openrouter.ai/api/v1/models` and
`GET https://openrouter.ai/api/v1/benchmarks`) and a **1-day (24-hour) local
cache**, driven by one canonical role policy in `shared/roles/requirements.json`
and one machine budget variable (`~/.config/mrcall-ai-kit/budget`: `low`,
`medium` default, `high`).

This covers `claude`, `opencode`, and `codex` on `main`, structured so `agy`
plugs into the same canonical policy and OpenRouter cache in a dedicated
post-merge follow-up once `agy-client` merges. High-stakes roles (`review`,
`verify`, `debugger`, `plan`, `orchestrate`) use `maximise` within the active
budget ceiling and always pin their freshly resolved model instead of inheriting
a weaker session model or running months-old frozen snapshots; `execute` uses
`satisfice` (coding floor `73`).

## Scope

- **Single canonical policy (`shared/roles/requirements.json`)**:
  - Move the six role rules (`execute`, `review`, `verify`, `debugger`, `plan`,
    `orchestrate`) into one top-level `"roles"` object with policy-declared
    `"effort"` per budget (`low`, `medium`, `high`), keeping `"common"`
    unchanged. Effort is policy-declared because Artificial Analysis
    benchmarks do not score per-effort variants.
  - Keep `"runtimes"` (`claude`, `opencode`, `codex`) only for per-runtime
    budget ceilings (`claude`: `10`/`20`/`null`; `opencode`: `5`/`20`/`null`;
    `codex`: `10`/`40`/`null` so flagship Codex models up to `$40/M` qualify
    at default `medium` as well as `high`), active role lists, and
    OpenRouter-to-client model ID mapping.
- **Single OpenRouter data source, 24-hour cache, and local rendering engine**:
  - OpenRouter `/api/v1/models` + `/api/v1/benchmarks` is the sole cross-client
    source of prices, context/tool capabilities, and Artificial Analysis scores.
    Local CLI listings (`opencode models` and `codex debug models`
    `visibility == "list"` / `supported_reasoning_levels`) act strictly as
    optional local reachability and effort-clamping filters when those CLIs are
    installed, never as separate ranking or pricing sources.
  - Cache the fetched OpenRouter payload locally at
    `~/.cache/mrcall-ai-kit/models-cache.json` with a 1-day TTL
    (`86400` seconds by default, overridable via
    `MRCALL_KIT_MODEL_CACHE_TTL_SECONDS`), protected by an exclusive file lock
    (`fcntl.flock`) and bounded HTTP timeout (`10s`) so concurrent sessions
    never double-fetch and network stalls never hang an agent.
  - Render each runtime's live agent files on demand from installed role
    sources (`~/.config/mrcall-ai-kit/roles/`) into a single live location per
    client (`~/.claude/agents/<name>.md`, `~/.codex/agents/<name>.toml` always
    as physical copy, `~/.config/opencode/agents/<name>.md`).
  - Eliminate the `3x` frozen snapshot directories
    (`~/.config/mrcall-ai-kit/agents/{low,medium,high}/`, committed
    `claude/agents/{low,medium,high}/`, committed
    `opencode/agents/{low,medium,high}/`, and flat unpinned
    `codex/agents/*.toml`). Retain `shared/roles/models.json` strictly as an
    offline/unauthenticated seed fallback (explicitly labeled stale whenever
    used, never treated as current when OpenRouter is reachable).
  - Credentials: read `OPENROUTER_API_KEY` from the environment first, falling
    back to an optional operator-created
    `~/.config/mrcall-ai-kit/openrouter.key` (`0600`) so non-login client hook
    subshells can authenticate without reading foreign credential stores. When
    offline or unauthenticated, degrade gracefully to the last cached selection
    (or seed fallback) and surface a clear staleness warning with cache age.
  - Preserve operator-edited agent files by verifying the manifest SHA-256
    digest before overwriting any runtime agent file.
- **Runtime auto-sync triggers (refresh when an agent or session starts)**:
  - **Claude Code**: hook `SessionStart` and `PreToolUse` (matcher `Agent`) to
    run `model-sync` (sub-20 ms no-op when cache is fresh and matches current
    budget; fetches OpenRouter when `>= 24h` old and atomically rewrites
    `~/.claude/agents/*.md`). M1 live probe verifies `PreToolUse(Agent)` takes
    effect on that exact delegation on `claude 2.1.323`.
  - **Codex**: hook `SessionStart` (and `PreToolUse` if `codex 0.177.4` fires
    it on `spawn_agent`, verified in M1) to run `model-sync` and atomically
    write physical copies into `~/.codex/agents/*.toml` (with `model` and
    M1-verified `model_reasoning_effort`).
  - **OpenCode (`2.5.0`)**: plugin (`opencode/plugins/model-sync.ts`) running
    `model-sync` at startup and (if M1 probe confirms OpenCode 2.5.0 exposes a
    dynamic agent/model hook) applying fresh models in-process; otherwise
    updating `~/.config/opencode/agents/*.md` for new OpenCode processes and
    documenting the verified reload limit.
  - Hook/plugin registration follows explicit installer/helper ownership and
    clean uninstallation (`install.sh` / `uninstall.sh` / registration helper,
    respecting Codex `/hooks` trust).
- **`/ai-budget`, `$ai-budget`, and `ai-help.sh`**:
  - `/ai-budget low|medium|high` writes only the budget variable
    (`~/.config/mrcall-ai-kit/budget`) and triggers `model-sync` immediately
    (re-rendering from the fresh 24h cache without network, or fetching
    OpenRouter if expired).
  - `/ai-budget refresh` forces an immediate live OpenRouter refresh ignoring
    the 24h TTL.
  - `/ai-budget` (no arguments) displays the active budget variable, cache
    age/TTL/source (`live-cache` vs `stale-fallback`), and each installed
    agent's active model (and effort on Codex).
  - Add `codex/skills/ai-budget/SKILL.md` and update `shared/commands/ai-budget.md`
    and `shared/scripts/ai-help.sh` (handling foreign unpinned `.toml` files
    without printing `None`).
- **Docs**: update `shared/roles/README.md`, `README.md`, `docs/user-guide.md`,
  `docs/platforms.md`, `docs/documentation-harness.md`, `shared/tutorial.md`, and
  `docs/active-context.md`.
- **Out of scope**:
  - `agy/agents/` integration and live `agy` verification (deferred to a
    post-merge follow-up after `agy-client` merges).
  - `muse` role-agent pinning (`muse` only shares `~/.agents/skills` on `main`).

## Constraints

- Never touch the `agy-client` worktree.
- OpenRouter (`/api/v1/models` + `/api/v1/benchmarks`) is the single upstream
  capability and pricing source; never build separate benchmark scrapers per
  client.
- Verify live on installed `claude 2.1.323`, `codex 0.177.4`, and
  `opencode 2.5.0` before finalizing hook/TOML/plugin mechanics (M1).
- Cover only `claude`, `opencode`, `codex`, `agy`, and `muse`; never mention
  Gemini CLI. All durable artifacts in English.
- Never fabricate benchmark scores or silently treat a stale fallback as fresh.
- Preserve operator-customized or foreign agent files (manifest SHA-256 digest
  ownership check before overwriting).

## Acceptance criteria

- One canonical `shared/roles/requirements.json` and one budget variable
  (`~/.config/mrcall-ai-kit/budget`) drive dynamic OpenRouter resolution and
  local agent rendering for `claude`, `opencode`, and `codex`, with zero frozen
  `{low,medium,high}` agent directories shipped or installed under
  `~/.config/mrcall-ai-kit/agents/`.
- Automated suites pass: `python3 -m unittest tests.test_resolver` (canonical
  schema, OpenRouter single-source resolution, 24h cache hit/miss/TTL expiry,
  lock/timeout/offline fallback, Codex `openai/*` mapping + local reachability
  filter + effort clamping, `VerifyNeverBelowExecute`), plus updated
  `tests/test_agents_generated.sh`, `tests/test_budget_install.sh`,
  `tests/test_ai_budget.sh`, `tests/test_codex_roles_install.sh`,
  `tests/test_debugger_install.sh`, `tests/test_help_is_complete.sh`,
  `tests/test_agent_profiles.sh`, `tests/test_tutorial_covers_features.sh`, and
  `python3 shared/scripts/doc-check.py --repo .`.
- Real-client and live/mock-OpenRouter checks verify:
  - Cache miss (`> 24h` or absent) fetches from OpenRouter and updates the 24h
    cache and runtime agent files; subsequent calls within 24h hit cache in
    `< 100 ms` with zero network calls.
  - `/ai-budget low|medium|high` updates only the budget variable and re-renders
    from cache immediately; `/ai-budget refresh` forces a live fetch.
  - Live `claude 2.1.323` and `codex 0.177.4` probes verify that launching
    `reviewer` runs on its dynamically resolved pinned model (even from a
    lightweight lead session on Codex) and respects the active budget.

## Assumptions

- `OPENROUTER_API_KEY` is required for live `/api/v1/benchmarks` fetches (HTTP
  401 without it); without a key or network, `model-sync` degrades cleanly to
  the last cached selection or seed fallback with an explicit staleness warning.
- M1 live probes establish exact hook reload timing on `claude 2.1.323`,
  `codex 0.177.4`, and `opencode 2.5.0`; any runtime reload limit (such as
  OpenCode process-start registry vs. plugin hook, or Codex `PreToolUse` scope)
  is handled explicitly and documented.
- `/ai-budget` ceilings remain a spending cap across all roles (`codex` default
  `medium` ceiling `$40` covers flagship Codex models; operator can toggle
  `maximise` roles to uncapped in `requirements.json` before M2 if desired).
