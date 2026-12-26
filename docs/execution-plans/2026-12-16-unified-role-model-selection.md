---
status: planned
---

# Execution Plan: Unified role model-selection policy across all clients

Approved brief: [2026-12-16-unified-role-model-selection.md](../briefs/2026-12-16-unified-role-model-selection.md)

## Goal and architectural contract

Unify role-to-model selection into one canonical top-level `"roles"` policy in
`shared/roles/requirements.json` driving `claude`, `opencode`, and `codex` (and
structured so `agy` can plug in during a dedicated post-merge follow-up once
`agy-client` merges).

Key invariants:
- **Canonical role rules + per-runtime ceilings/mapping**: Once M4 cuts over the
  committed data, `shared/roles/requirements.json` holds the six role
  definitions (`execute`, `review`, `verify`, `debugger`, `plan`,
  `orchestrate`) in top-level `"roles"` with policy-declared `"effort"` per
  budget (`low`, `medium`, `high`). Under `"runtimes"`, each runtime declares
  only its `"ceilings"` (`low`, `medium`, `high`), its active `"roles"` list,
  and runtime-specific candidate/ID behavior.
- **Codex candidate reachability & effort clamping**: `resolve-models.py` selects
  Codex models from `openai/*` catalogue entries mapped to `<slug>`, filtered
  when `codex` is on `PATH` to slugs with `visibility == "list"` in
  `codex debug models` (excluding OpenRouter `*-pro` variants and hidden
  models), saves/replays `codex-models.json` via `--save`/`--fixture`, records
  `codex_models_checked` in `models.json`, and clamps policy-declared effort to
  each chosen model's `supported_reasoning_levels` when available.
- **Budget-rendered Codex agents & physical copy mode**: `codex/agents/` moves
  at M4 cutover from flat `codex/agents/*.toml` to
  `codex/agents/{low,medium,high}/*.toml`. `install.sh` places all three budget
  renderings in `~/.config/mrcall-ai-kit/agents/codex/{low,medium,high}/*.toml`
  and places the active budget at `~/.codex/agents/*.toml` always in physical
  `copy` mode. `ai-budget.py` switches Codex TOMLs via atomic physical copy
  using the manifest SHA-256 digest (`fields[5]`) to preserve operator-edited
  TOMLs, and `codex/skills/ai-budget/SKILL.md` exposes `$ai-budget` to Codex
  users.
- **Credential-gated cutover isolation (no M2/M3 deadlock)**: Because
  `shared/roles/models.json` currently has no `"codex"` runtime entry and live
  refresh requires `OPENROUTER_API_KEY`, **all committed data cutovers**
  (`shared/roles/requirements.json`, `shared/roles/agents.json`,
  `shared/roles/models.json`, generated `claude/agents/`, `opencode/agents/`,
  `codex/agents/{low,medium,high}/*.toml`, and committed-repo assertions in
  `CommittedData` / shell suites) belong exclusively to **M4**. M2 and M3 keep
  full pre-cutover compatibility on the live repository while verifying the new
  canonical schema, Codex resolver, budget rendering, and `/ai-budget`
  switching in fixture/scratch checkouts so M2 and M3 pass independently even
  before `OPENROUTER_API_KEY` is provided. Never fabricate `models.json`
  entries.

## Dependencies and ordering

```
M1 (Live Codex TOML probe)
  └─> M2 (resolve-models.py canonical + codex support, dual-compat pre-M4 + fixture tests)
        └─> M3 (build-agents.py, install.sh, ai-budget.py, ai-help.sh, $ai-budget skill, scratch tests)
              └─> M4 (Credential-gated live refresh with OPENROUTER_API_KEY + committed cutover & repo tests)
                    └─> M5 (Real-client Codex end-to-end verification)
                          └─> M6 (Documentation reconciliation, doc-critic, completion check, separate final review)
```

External / non-code constraints:
- Do not touch `/home/mal/worktrees/mrcall-ai-kit/agy-client`.
- `agy` rendering and live verification belong to a separate post-merge
  brief/plan; `muse` is explicitly out of scope for role-agent pinning.
- M4 requires `OPENROUTER_API_KEY` from the operator (`BLOCKED` checkpoint if
  unavailable when M4 begins).

## Milestones

### M1 — Live Codex TOML field probe (`model`, `model_reasoning_effort`, take-effect timing)
- **Owner**: Lead (or `verify` role with isolated `HOME`).
- **Scope**: No repository file edits. Run an isolated temporary `HOME` probe on
  installed `codex-cli 0.177.4`:
  1. Create a temporary `~/.codex/agents/probe.toml` pinning `model = "gpt-6.2-sol"`
     (or `gpt-6.3-astra`) and `model_reasoning_effort = "high"`, with
     `sandbox_mode = "read-only"`.
  2. Launch a Codex session with a distinct lightweight lead model (e.g.
     `codex exec -m gpt-6-luna ...`) that spawns the custom `probe` agent.
  3. Inspect the spawned child session rollout JSONL under `$HOME/.codex/sessions/`
     to verify whether `codex-cli` accepts `model` and `model_reasoning_effort`
     without error and actually runs the child turn on the pinned model and
     reasoning effort rather than inheriting `gpt-6-luna`.
  4. Test whether modifying `~/.codex/agents/probe.toml` is picked up by an
     already-running Codex session on the next spawn or only in newly started
     sessions (needed for `ai-budget.py` `TAKES_EFFECT["codex"]` wording).
- **Verification**: Real command output and rollout JSONL evidence recording:
  - accepted/ignored status for `model`,
  - accepted/ignored status for `model_reasoning_effort`,
  - session reload / take-effect behavior.
- **Gate**: Record M1 outcome before writing M2/M3 emission logic. If
  `model_reasoning_effort` is refused or silently ignored, omit it from
  `codex_body()` in M3 and record the verified limit in M6 docs.

### M2 — `resolve-models.py` canonical-policy and Codex support (pre-cutover compatible)
- **Depends on**: M1.
- **Files owned**:
  - `shared/scripts/resolve-models.py`
  - `tests/test_resolver.py`
  (Committed `shared/roles/requirements.json` and `CommittedData` assertions
  stay untouched until M4 so committed repo tests remain green before
  `OPENROUTER_API_KEY`.)
- **Changes**:
  - `shared/scripts/resolve-models.py`:
    - Update `load_requirements()` to accept **both** the canonical top-level
      `"roles"` schema (with policy-declared `"effort"` per budget and
      per-runtime `"roles"` list + `"ceilings"`) and the legacy pre-M4
      per-runtime `"roles"` dict (until M4 cuts over `requirements.json` and
      M4 optionally drops or keeps legacy support).
    - Update `load_agents()` to include `codex` agents whenever `"codex"` is
      present in `req["runtimes"]`, and update `current_model()` to parse `.toml`
      via `tomllib` (for both flat and `{budget}` `src` templates).
    - Add `codex_models()` invoking `codex debug models` (with
      `FIXTURE_CODEX = "codex-models.json"` for `--save`/`--fixture`), extracting
      `visibility == "list"` slugs and per-slug `supported_reasoning_levels`.
    - Extend `model_id()` (`codex`: `catalogue_id.split("/", 1)[1]`),
      `runtime_pool()` (`codex`: `openai/*` entries filtered to
      `visibility == "list"` when checked), `old_price()`, `document()`
      (including `codex_models_checked` and clamped policy-declared `effort`
      per role), and `report()`.
  - `tests/test_resolver.py`:
    - Keep `CommittedData` passing against pre-cutover committed files until M4.
    - Update `Kit.__init__()` to render `.toml` files for `codex` entries and
      add canonical-schema + `openai/*` fixture suites testing:
      - Codex `openai/*` candidate mapping,
      - `codex debug models` `visibility == "list"` filtering (rejecting
        `*-pro` and `visibility == "hide"` entries),
      - effort propagation and clamping against `supported_reasoning_levels`,
      - `--save` / `--fixture` replay with `codex-models.json` and
        missing-`codex` degradation (`codex_models_checked: false`),
      - `VerifyNeverBelowExecute` invariant across `claude`, `opencode`, and
        `codex`.
- **Verification**: `python3 -m unittest tests.test_resolver` passes completely
  on the repository prior to M4.
- **Gate**: Milestone review by fresh `kit_reviewer` before dependent M3 work.

### M3 — Budget-rendered Codex support in builder, installer, `/ai-budget`, `$ai-budget`, and `ai-help.sh`
- **Depends on**: M1, M2.
- **Files owned**:
  - `shared/scripts/build-agents.py`
  - `shared/scripts/ai-budget.py`
  - `shared/scripts/ai-help.sh`
  - `codex/skills/ai-budget/SKILL.md` (new)
  - `install.sh`
  - `tests/test_agents_generated.sh`
  - `tests/test_budget_install.sh`
  - `tests/test_ai_budget.sh`
  - `tests/test_codex_roles_install.sh`
  - `tests/test_debugger_install.sh`
  (Committed `shared/roles/agents.json` and committed `codex/agents/*.toml`
  cut over in M4; existing repo-targeting checks in the shell suites remain
  compatible with pre-cutover repo files while new scratch-checkout subtests
  exercise the post-cutover budget-rendered Codex layout end to end.)
- **Changes**:
  - `shared/scripts/build-agents.py`:
    - Parse both `model` and optional `effort` from `models.json`.
    - Detect per-entry whether a Codex entry's `src` carries `{budget}`: when
      `src` is `codex/agents/{budget}/<name>.toml` (and `models.json` holds
      `"codex"`), render `codex/agents/{low,medium,high}/<name>.toml` via
      `codex_body(entry, model, effort)` emitting `model = ...` and (if M1
      confirmed Codex honors it) `model_reasoning_effort = ...`; otherwise keep
      rendering flat `codex/agents/<name>.toml` until M4 flips `agents.json`.
    - `strays()` catches and removes old flat `codex/agents/*.toml` once M4
      switches `agents.json` to `{budget}`.
  - `install.sh`:
    - In the `$WANT_CODEX` block, support both `codex/agents/$BUDGET/*.toml`
      (budget-rendered layout: validate `$BUDGET` against `$BUDGETS` before
      globbing, mirror `codex/agents/{low,medium,high}/*.toml` into
      `~/.config/mrcall-ai-kit/agents/codex/{low,medium,high}/*.toml`, and place
      active `$BUDGET` at `~/.codex/agents/*.toml` in forced `copy` mode) and
      the pre-M4 flat `codex/agents/*.toml` fallback when `codex/agents/$BUDGET`
      does not yet exist on disk.
    - Install `codex/skills/ai-budget` into `$CODEX_SKILLS_DIR/ai-budget` under
      `doc-harness` (always valid because `$ai-budget` calls `ai-budget.py`,
      which reports all installed budget-switched agents).
    - Update `print_help` and closing summary cleanly (printing Codex budget
      status when budget-rendered agents are installed).
  - `shared/scripts/ai-budget.py`:
    - Add `codex` under managed runtimes (`HOME / ".codex" / "agents"`,
      `.toml` suffix) with forced `copy` mode handling (replacing the old file
      in-place with atomic physical copy).
    - Parse `model` and `model_reasoning_effort` from `.toml` using `tomllib`
      in `model_of()` / display formatting.
    - Upgrade `still_the_kits()` for `copy` mode to accept the manifest's 6th
      column (`fields[5]` SHA-256 content digest matching `install.sh`'s
      `item_digest()`): when `fields[5]` is non-empty, require
      `item_digest(dest) == fields[5]` so operator-edited `~/.codex/agents/*.toml`
      files are preserved and reported left alone; for legacy 5-field manifest
      rows where `fields[5]` is empty, match `uninstall.sh`'s fallback (compare
      against `src` when present, else `is_file() and not is_symlink()`).
    - Guard `not path.exists()` in `plan()`'s `copy` branch so a dangling
      symlink in `~/.config/mrcall-ai-kit/agents/codex/<budget>/<name>.toml`
      (created when `--mode symlink` is combined with a moved checkout) raises
      `Refused` cleanly instead of `FileNotFoundError`.
    - Update `TAKES_EFFECT["codex"]` from M1's measurement, and omit the
      obsolete `codex_role_note()` whenever Codex budget-rendered TOMLs are
      managed (keeping a fallback note only if unpinned flat Codex TOMLs exist).
  - `codex/skills/ai-budget/SKILL.md`:
    - Skill matching `shared/commands/ai-budget.md` behavior, instructing Codex
      to run `python3 "$HOME/.config/mrcall-ai-kit/ai-budget.py" --report <budget>`
      and print the output verbatim.
  - `shared/scripts/ai-help.sh`:
    - Read `~/.codex/agents/*.toml` safely with `tomllib`: when `"model"` is
      present and non-empty, format `` `<model>` `` (or
      `` `<model> (<effort>)` `` when `model_reasoning_effort` is present);
      when `"model"` is absent (e.g., foreign `.toml` files), emit
      `inherits session model` (never `` `None` ``).
  - Tests in M3:
    - Keep repo-targeting assertions working against pre-M4 committed files, AND
      add scratch-checkout tests in `tests/test_agents_generated.sh`,
      `tests/test_budget_install.sh`, `tests/test_ai_budget.sh`, and
      `tests/test_codex_roles_install.sh` (using a `$TEST_ROOT` copy of the
      checkout with canonical `requirements.json`, `{budget}` `agents.json`,
      and fixture-resolved `models.json`) verifying:
      - `build-agents.py` renders `codex/agents/{low,medium,high}/*.toml` and
        removes old flat `codex/agents/*.toml`,
      - `install.sh` installs `codex/skills/ai-budget`, places physical copies
        in `~/.codex/agents/*.toml` and all 3 budgets in `AGENT_HOME`, and
        validates `$BUDGET` before Codex globbing,
      - `ai-budget.py` switches `~/.codex/agents/*.toml` atomically in copy and
        symlink installs, refuses dangling symlinked renderings in copy mode,
        leaves operator-modified `.toml` files alone via `fields[5]` digest,
        and preserves legacy 5-field rows,
      - `ai-help.sh` prints pinned Codex models without printing `` `None` ``
        for foreign `.toml` files.
- **Verification**: Run all suites on the pre-cutover repo plus the new M3
  scratch-checkout checks:
  - `python3 -m unittest tests.test_resolver`
  - `bash tests/test_agents_generated.sh`
  - `bash tests/test_budget_install.sh`
  - `bash tests/test_ai_budget.sh`
  - `bash tests/test_codex_roles_install.sh`
  - `bash tests/test_debugger_install.sh`
  - `bash tests/test_help_is_complete.sh`
  - `bash tests/test_agent_profiles.sh`
- **Gate**: Milestone review by fresh `kit_reviewer`.

### M4 — Credential-gated live OpenRouter refresh and committed cutover
- **Depends on**: M2, M3, and operator providing `OPENROUTER_API_KEY`.
- **Files owned**:
  - `shared/roles/requirements.json` (committed canonical policy with top-level `"roles"` + `"codex"` runtime ceilings `[10, 40, null]`)
  - `shared/roles/agents.json` (committed `codex/agents/{budget}/<name>.toml` paths)
  - `shared/roles/models.json` (live refreshed selections for `claude`, `opencode`, `codex`)
  - `claude/agents/{low,medium,high}/*.md`
  - `opencode/agents/{low,medium,high}/*.md`
  - `codex/agents/{low,medium,high}/*.toml` (replacing flat `codex/agents/*.toml`)
  - `tests/test_resolver.py`, `tests/test_agents_generated.sh`,
    `tests/test_budget_install.sh`, `tests/test_ai_budget.sh`,
    `tests/test_codex_roles_install.sh`, `tests/test_debugger_install.sh`
    (flip committed-repo assertions from legacy flat/unpinned expectations to
    the cut-over canonical schema and budget-rendered Codex layout)
- **Procedure**:
  1. Check `OPENROUTER_API_KEY`. If unset, stop cleanly and report `BLOCKED` on
     the missing operator credential (leaving committed repository data
     consistent and never fabricating `models.json`).
  2. Flip `shared/roles/requirements.json` to the canonical top-level `"roles"`
     schema (with `"codex"` runtime) and `shared/roles/agents.json` Codex `src`
     paths to `codex/agents/{budget}/<name>.toml`.
  3. With `OPENROUTER_API_KEY` set and both `codex` and `opencode` on `PATH`,
     run:
     - `python3 shared/scripts/resolve-models.py --apply`
     - `python3 shared/scripts/build-agents.py`
  4. Update committed-repo assertions in `tests/test_resolver.py`
     (`CommittedData`), `tests/test_agents_generated.sh`,
     `tests/test_codex_roles_install.sh`, `tests/test_debugger_install.sh`,
     `tests/test_budget_install.sh`, and `tests/test_ai_budget.sh`.
  5. Inspect `shared/roles/models.json` (`as_of` timestamps refreshed,
     `codex_models_checked: true`, `opencode_models_checked: true`, all
     `VerifyNeverBelowExecute` checks satisfied).
- **Verification**: Full automated suite on committed repo files:
  - `python3 -m unittest tests.test_resolver`
  - `bash tests/test_agents_generated.sh`
  - `bash tests/test_budget_install.sh`
  - `bash tests/test_ai_budget.sh`
  - `bash tests/test_codex_roles_install.sh`
  - `bash tests/test_debugger_install.sh`
  - `bash tests/test_help_is_complete.sh`
  - `bash tests/test_agent_profiles.sh`
- **Gate**: Milestone review by fresh `kit_reviewer`.

### M5 — Real-client end-to-end verification (Codex)
- **Depends on**: M4.
- **Scope**: No repo code changes unless a defect is uncovered.
- **Procedure**:
  1. In an isolated temporary `HOME`, run:
     `HOME="$TEST_HOME" ./install.sh --environment codex --features doc-harness --mode copy --on-exist overwrite --yes`
  2. Verify `~/.codex/agents/*.toml` are physical files (not symlinks) matching
     `codex/agents/medium/*.toml` and `~/.agents/skills/ai-budget/SKILL.md` is
     installed.
  3. Launch `codex-cli 0.177.4` with `-m gpt-6-luna` (lightweight lead model)
     and spawn the installed `reviewer` agent on a read-only check; inspect the
     rollout JSONL to confirm `reviewer` executed on its pinned `medium`-budget
     model (and effort, if emitted).
  4. Run `HOME="$TEST_HOME" python3 "$TEST_HOME/.config/mrcall-ai-kit/ai-budget.py" low`
     and verify `~/.codex/agents/*.toml` updated atomically to `low`-budget
     physical copies, `ai-help.sh` prints the `low` models, and
     `HOME="$TEST_HOME" ./uninstall.sh --yes` cleanly removes all installed files.

### M6 — Documentation reconciliation, `doc-critic`, and separate final review
- **Depends on**: M5.
- **Files owned**:
  - `shared/roles/README.md`
  - `README.md`
  - `docs/user-guide.md`
  - `docs/platforms.md`
  - `docs/documentation-harness.md` (Delegation boundary: replace "Codex roles inherit the session model" with pinned budget-rendered role behavior)
  - `shared/tutorial.md` (`/ai-budget` section covering Codex `$ai-budget` and pinned Codex role models; also run `bash tests/test_tutorial_covers_features.sh`)
  - `docs/active-context.md`
  - `docs/active-context-archive.md` (only if displaced narrative must be archived)
  - `CHANGELOG.md` (`Unreleased` entry; release via `doc-end` Phase 5 unless withheld)
- **Procedure**:
  1. Reconcile all affected documentation in English present tense (including
     `docs/documentation-harness.md`, `shared/tutorial.md`, and
     `docs/active-context.md` lines describing Codex role inheritance and
     `/ai-budget`, plus verified runtime limits from M1/M5).
  2. Execute `doc-end`: mechanical gate (`python3 shared/scripts/doc-check.py --repo .`),
     explicit `doc-critic` invocation over affected changed and unchanged docs plus
     living-context shape check, and completion check (`--completion check`).
  3. Run a **separate final review** (`kit_reviewer`, gate kind `final`) over the
     full integrated diff, milestone verdicts, final-user evidence, and critic
     output before baseline advancement (`--completion finalize`) and release.

## Risks and rollback

- **Risk 1: Codex rejects or ignores `model_reasoning_effort` in agent TOMLs**.
  M1 tests this before M2/M3 emit it. Fallback: omit `model_reasoning_effort`
  from `codex_body()` while keeping `model`, and document the verified Codex
  runtime behavior in `docs/platforms.md` and `shared/roles/README.md`.
- **Risk 2: Operator-customized `~/.codex/agents/*.toml` overwritten on budget switch**.
  Mitigated in M3 by strengthening `ai-budget.py`'s `still_the_kits()` for copy
  mode to verify the SHA-256 content digest in `installed.tsv` (`fields[5]`)
  before replacing a file, matching `uninstall.sh`'s `owned_item()` contract.
- **Risk 3: `OPENROUTER_API_KEY` absent at M4**.
  Code and fixture tests remain cleanly separated from the committed data
  cutover so the repository never lands in a broken or fabricated state; M4
  pauses explicitly with `BLOCKED` until the key is supplied.
- **Rollback**: All changes are tracked in Git and manifest-driven in
  `install.sh`/`uninstall.sh`. Reverting the commit(s), running
  `python3 shared/scripts/build-agents.py`, and re-running
  `./install.sh --on-exist overwrite` restores flat Codex TOMLs cleanly.
