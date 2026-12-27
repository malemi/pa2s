---
status: active
---
# Keep each role's model current, on every client

[Brief](../briefs/2026-12-16-unified-role-model-selection.md)

Rewritten on 2026-12-26; the first version is in commit `7ff3c55`.

| Milestone | Gives | Needs | Size |
|---|---|---|---|
| M1 Current choices | today's best models in the next release, refresh without a key | nothing | 3 source files, about 60 lines, plus tests, generated files and docs |
| M2 Daily refresh | hourly freshness checks for Claude Code and OpenCode | nothing | 8 source files, about 300 lines, plus tests and docs |
| M3 Codex | Codex roles on their own model | the operator's Codex allowance, for two short sessions | about 8 files |
| M4 Antigravity CLI | the same on `agy` | the operator's Antigravity allowance, for two short sessions | about 6 files |

M2 depends on M1. M3 and M4 depend on M2 and not on each other. Each milestone is
reviewed, released and useful alone. One owner per milestone.

## M1 — Current choices

**Changes**

- `shared/scripts/resolve-models.py`: take the scores from each catalogue
  entry's `benchmarks.artificial_analysis`. Remove the request to
  `/benchmarks`, the key, the join on `canonical_slug` and the code only they
  need. `INDEX_FIELDS` becomes `intelligence` and `coding_agent`
  (`coding_agent_index`). An entry without scores is not a candidate, as now.
  Requirements that name an unknown index are refused, as now.
- `shared/roles/requirements.json`: `execute` ranks on `coding_agent` with floor
  55; `plan` and `orchestrate` rank on `intelligence` and each declares
  `ceilings: {"medium": 6}` in its rule. Keep the runtime ceilings and their
  existing fallback for roles without an explicit ceiling. Validate role
  overrides against the runtime's budget names and prices. Apply an explicit
  role ceiling independently of any runtime ceiling increase, and refuse the
  refresh if no eligible model meets that ceiling. Report the role's ceiling
  in the selection and the printed result.
- `shared/scripts/build-agents.py`: change only if it reads a field that M1 removes.
- Run `resolve-models.py --apply` with `opencode` on the `PATH`, then
  `build-agents.py`. `models.json` and the 33 renderings change by generation.
- `tests/test_resolver.py`: fixtures in the new shape; drop the tests of the
  key and of the join; add one for an entry whose index is null. Cover the
  role-specific medium cap, unchanged picks for the other roles and budgets,
  and refusal without writing when the cap has no eligible candidate.
- `install.sh`: under `--on-exist backup`, `install_item()` first asks
  `unchanged_installed_item()`: a file whose digest matches the manifest is
  replaced without a new backup, and a backup already recorded stays recorded.
  This prerequisite is needed before installing M1 because the maintainer
  already has existing backups. Exercise it through a repeated copy install.
- Docs: `shared/roles/README.md`, and every line that says a key is needed
  (`git grep -n OPENROUTER_API_KEY`, leaving briefs, plans and archives alone).

**Expected result**, from a trial run of the resolver with these rules on the
catalogue of 2026-12-26:

| Runtime | Budget | `reviewer`, `verify`, `debugger` | `execute` | `plan`, leads |
|---|---|---|---|---|
| Claude Code | low | Sonnet 5.6 | Sonnet 5.6 | not used |
| Claude Code | medium, high | Opus 5.6 | Sonnet 5.6 | not used |
| OpenCode | low | GPT-6.1 Terra | below the floor: `subq-savant-1.5` | GPT-6.1 Terra |
| OpenCode | medium | Opus 5.6 | Sonnet 5.6 | GPT-6.1 Terra ($5, intelligence 47) |
| OpenCode | high | Opus 5.6 | Sonnet 5.6 | Opus 5.6 |

A different result is accepted when the refresh's printed scores explain it
and the explicit role caps are respected. The free catalogue and `opencode
models` confirm the prior OpenCode medium plan and leads used
`openrouter/qwen/qwen3.8-max-0902` at $6, and that GPT-6.1 Terra is the
highest-intelligence reachable candidate at or below $6.

**Done when**

- The refresh runs with `OPENROUTER_API_KEY` unset, and `tests/test_resolver.py`,
  `tests/test_agents_generated.sh`, `tests/test_ai_budget.sh` and
  `tests/test_budget_install.sh` pass.
- The kit is installed on the maintainer's machine and `/ai-budget` prints the
  new models. The milestone review is then delegated to the installed `reviewer`,
  and its transcript (`message.model`) names the new model. The review is due
  anyway, so this costs nothing extra.
- `opencode debug agent reviewer` on OpenCode 1 or `opencode debug agents
  --standalone` on OpenCode 2 resolves the new model. It calls no model.

**M1 results**

- A keyless catalogue refresh on 2026-12-26 selects all 33 budgeted agents,
  including Opus 5.6 for the medium review roles and GPT-6.1 Terra ($5) for
  medium OpenCode planning and leads. The 37 resolver tests and generation,
  budget switch, budget install and Codex role installation suites pass.
- A real copy install updates 114 owned destinations, retains all 22 prior
  latest backup references and creates no backups. `ai-budget.py` reports
  the expected medium choices. OpenCode 2.5.0 `debug agents --standalone`
  resolves `reviewer` to `openrouter/anthropic/claude-opus-5.6`.
- Claude Code 2.1.357 runs one real installed `reviewer` delegation, from a
  Fable 5.2 parent. The child transcript records `message.model` as
  `claude-opus-5-6`, and the model-pin comparison returns APPROVED. The
  milestone integration review was conducted in Codex. No OpenRouter model
  request is made. M1 acceptance passes.

## M2 — Daily refresh

The installed-directory migration is verified and installed before M2. Isolated
M2 source work may proceed during its release CI; merge, installation and live
activation follow the published migration version. Budget refresh uses the
new PA²S roots.

**Commands**, all in `shared/scripts/ai-budget.py`:

- `ai-budget refresh`: choose again now and apply.
- `ai-budget auto on|off`: add or remove one hourly cron line that runs
  `ai-budget.py refresh --if-stale`. Off by default.
- `ai-budget` with no argument also prints the date of the choice and whether
  the daily refresh is on.

**Behaviour**

- `refresh` imports the installed resolver, chooses for all three budgets and
  writes the selection to `~/.config/pa2s/models.json`. It then sets the
  `model:` line in each installed rendering of
  `~/.config/pa2s/agents/<runtime>/<budget>/` and in the live agent
  file. Only that line changes. A budget switch keeps copying renderings, so it
  needs no network.
- `--if-stale` reuses a complete selection less than 24 hours old, made with
  the current requirements and, for OpenCode, a verified route listing. Otherwise
  it downloads the catalogue when the client can be resolved. Reapplying a saved
  selection restores current models after a kit update has put shipped ones back.
- A failed download, an unreadable answer or a role without a candidate changes
  no agent file. The message goes to the kit's log, not to cron mail.
- A file is changed only when its digest matches the last one in
  `installed.tsv`. The budget switch gets the same check: today it takes any
  regular file at a recorded path for the kit's own. Each change is written
  atomically and appended to `installed.tsv` with the new digest and the backup
  already recorded. An unchanged file adds no line.
- An installation in symlink mode is refused with one sentence: its files are
  the checkout's, and `resolve-models.py --apply` refreshes those.
- `opencode` may be absent from cron's `PATH`, so `auto on` stores the current
  `PATH` in the line. When `opencode` is absent or `opencode models` fails, a
  machine refresh keeps the previous OpenCode choice and the other clients go on.
  The resolver changes for this: today an absent `opencode` makes every catalogue
  entry a candidate, and a failing one stops every client. The selection
  therefore records a date per client, `--if-stale` judges each client by its
  own date, and `/ai-budget` prints it.
- One lock covers `refresh` and a budget switch. A busy lock ends the hourly run
  quietly and gives the operator a message.
- The cron block has its own markers. Its writer takes the per-user lock that
  supervision uses for the crontab. That lock (`mutation_lock`,
  `_home_directory_lock` and `BUSY` in `shared/supervision/cron.py`) is installed
  only with supervision, so it moves to a small module of its own that both
  import and that is installed beside each of them. The writer reads "no crontab
  for" as an empty crontab, stops on any other read error, leaves every other
  line alone, and reports a machine without `crontab`, where `ai-budget refresh`
  still works by hand.

**Files**

- `shared/scripts/ai-budget.py`, `shared/scripts/resolve-models.py` (find its
  data beside the installed script as well as in the checkout),
  `shared/commands/ai-budget.md`, the new lock module and
  `shared/supervision/cron.py`.
- `install.sh`: install the resolver with `requirements.json` and `agents.json`.
  Install the lock module with `doc-harness` and with supervision. Reuse the
  ownership-aware backup handling from M1 for refreshed files.
- `uninstall.sh`: remove the cron block, the selection, the log and the lock module.
- Tests: extend `tests/test_ai_budget.sh` and `tests/test_budget_install.sh`,
  with a local server for the catalogue and a stand-in `crontab`; run
  `tests/test_supervision_cron.py` and `tests/test_supervision_install.py` for the
  moved lock.
- Docs: `docs/commands.md`, `docs/user-guide.md`, `docs/pa2s.md`,
  `shared/roles/README.md`, `shared/tutorial.md`.

**Done when**, in an isolated home with the installed files

- a stale selection is refreshed, a fresh one makes no request, and a refresh
  after a kit update restores the current models;
- after a refresh, a switch to each budget with the server stopped puts the
  refreshed models for that budget in place;
- a symlink installation is refused and its checkout is unchanged;
- with no server, with a truncated answer and without `opencode`, the agent files
  are byte-identical to those before the run, except that the last case still
  refreshes Claude Code, and OpenCode's older date is shown and is retried at the
  next run;
- an edited agent file survives a refresh and a budget switch;
- an update leaves no extra backup, and uninstalling leaves neither the cron
  block nor a changed agent file behind;
- on the maintainer's machine the job is switched on, and one real hourly run
  shows in the log.

**M2 results**

- The installed resolver and budget CLI use per-client selection dates and
  requirements hashes, cached reapplication after upgrade, manifest-bound
  model updates and interrupted-update recovery. The resolver suite passes
  47 tests, including malformed identifiers and valid provider aliases. The
  actual isolated budget and installation suites verify keyless refresh,
  offline switches, cache reapplication, edited-file preservation, invalid
  data refusal, missing OpenCode fallback, and cron/uninstall handling. The
  supervision cron and install compatibility suite passes all 26 tests.
- The maintainer's real installation updates all four clients, retaining all
  91 existing backup references and the medium budget. The keyless manual
  refresh at 2026-12-27T02:37:26Z sets both client dates and selects Opus 5.6
  for medium review, Sonnet 5.6 for execution and GPT-6.1 Terra for OpenCode
  planning/leads. Native OpenCode standalone agent resolution returns the
  expected reviewer route without a model call.
- `auto on` registers one hourly entry with the activating PATH deduplicated
  by exact component. The scheduled job actually runs at 02:39:03Z and logs
  `Refresh: saved selection; 0 model files changed.` Both selection dates,
  cache, manifest and unrelated crontab lines remain unchanged across that
  real scheduled execution. Installed status reports `Daily refresh: on`.
  M2's live acceptance passes.

**Release compatibility correction**

An upgrade directly from the pre-rename release can refresh a previously
installed caller while the current feature selection omits its feature. The
copy-mode integration test reaches the refreshed supervision CLI and exposes
a missing shared lock import. The existing migration transaction must include
new runtime dependencies of retained, verified installation records:

- The retained supervision cron module needs its adjacent `cron_lock.py`.
- Retained `ai-budget.py` needs the adjacent budget cron and lock modules,
  resolver, role requirements, agent map and shipped selection.

Use the current installer inventory and the retained caller's effective
installation mode. The [copy conversion follow-up](2026-12-27-legacy-symlink-bootstrap-and-upgrade-guidance.md#m1--transactional-copy-conversion)
uses copy mode for verified legacy symlinks and their dependencies when copy
mode is requested. Stage and journal absent dependencies under the existing transaction,
verify ownership of existing dependencies, preserve existing backups, and
refuse unowned conflicts before mutation. The existing rollback restores both
moved roots and newly installed files. Symlink mode keeps the existing
persistent-source validation. Exercise direct copy and symlink upgrades from
the pre-rename release with omitted previously installed features, including
the real budget and supervision entry points and uninstall. The budget status
comparison keeps the exact previous roster and budget output and checks the
new client selection dates and refresh status.

The transaction suite passes all 18 tests, including foreign dependency
refusal and interrupted installation recovery; the state suite passes 34.
Both direct previous-release integration paths pass with only shortcuts
selected. They verify the seven new dependency records and their copy/symlink
modes, budget and supervision CLI status, repeat upgrade and uninstall.

## M3 — Codex (uses the operator's Codex allowance)

1. **Probe first**, in an isolated home with the operator's login. An agent file
   that sets `model` is started from a session on a lighter model. The child's
   session record must name the pinned model. The same session then starts it
   again after the file is changed, which shows when a change takes effect. If
   Codex ignores `model`, record that in `docs/platforms.md` and stop M3.
2. Add a `codex` runtime to `requirements.json`: `review`, `verify`, `debugger`
   and `plan` maximise intelligence, `execute` as on the other clients. Proposed
   ceilings are $10, $40 and none. Candidates are `openai/*` entries whose name
   `codex debug models` lists as visible. Without that list the files stay as they are.
3. Render the Codex agents once per budget like the others, always as physical
   files, and let `/ai-budget` and the daily refresh handle `.toml`, from the same
   selection file. Add an `ai-budget` skill for Codex.
4. Update the texts that say Codex roles inherit the session's model.

**Done when** a `reviewer` started from a light Codex session runs on its pinned
model, a budget switch changes it, and the M2 checks pass for Codex files.

## M4 — Antigravity CLI (uses the operator's Antigravity allowance)

The same steps as M3. The probe also settles which form of the name an agent file
takes, because `agy models` lists one entry per model and effort, such as
`gemini-4-neon-high`. That list has no price or score, so each name is matched to
its catalogue entry by an explicit table in `requirements.json`; a name missing
from the table is not a candidate. If the client accepts no model in an agent
file, M4 ends with that fact in `docs/platforms.md`.

## Not verified by this plan

- An OpenCode agent answering on its new model. That is a paid OpenRouter call,
  and no milestone depends on it.
- Claude Code's fallback for a model the account cannot use, which is taken from
  its documentation.

## Closure and rollback

Each milestone ends with `doc-end` and a separate final review, then a release.
To undo M1, revert it and reinstall. To undo M2 on a machine, run
`ai-budget auto off` and reinstall. M3 and M4 return to inheriting when `model`
is removed from the files.
