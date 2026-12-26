# Keep each role's model current, on every client

Rewritten on 2026-12-26. The first version, and the plan that went with it, are
in commit `7ff3c55`; neither was implemented.

## Problem

The kit chooses each role's model from data, but the choice is made once, on the
maintainer's machine, and shipped. `shared/roles/models.json` dates from
2026-09-25. Every model it chose has since been overtaken: `reviewer` at medium
runs on Opus 5.5 while Opus 5.6 costs the same and scores higher.

On Codex and Antigravity CLI there is no choice at all. A role inherits the
session's model, so a review started from a light session is done by a light
model, which defeats the purpose of the role.

## What the operator requires

1. When a role agent starts, its model follows the budget in force and data at
   most one day old.
2. `low`, `medium` and `high` are a setting, not three frozen downloads.
3. `reviewer` runs on a strong model, never on whatever the session happens to use.
4. OpenRouter is the single source of prices and scores, for every client.
5. An agent always starts, also with no network or when the choice fails.

## Facts established on 2026-12-26

- **No key is needed.** The free catalogue, `GET /api/v1/models`, carries the
  Artificial Analysis scores in each entry (`benchmarks.artificial_analysis`).
  `GET /api/v1/benchmarks`, which the resolver reads today, answers 401 without
  a key.
- **A refresh with today's rules would fail.** In the free catalogue
  `coding_index` and `agentic_index` are null for every model. Three roles rank
  on them: `execute`, `plan` and `orchestrate`. A run of the resolver on that
  data stops with "no candidate at any price for execute". `intelligence_index`
  has 76 values among the catalogue's scored entries and `coding_agent_index` 67.
  What the keyed endpoint returns today is unknown.
- **The scale moved.** Opus 5.5 went from 57.6 to 55 on intelligence. The
  `execute` floor of 73 belongs to an index that is no longer published there.
- **Claude Code survives a wrong choice.** Its documentation says that it
  switches to a fallback model when the account cannot use the requested one.
  Its aliases (`opus`, `sonnet`) are not a substitute for full ids: a subagent
  that asks for `opus` from an older Opus session gets the older version.
- **When a changed file takes effect.** Claude Code reads agent files again
  before a delegation; OpenCode reads them when its process starts
  ([record](../known-issues-and-solutions.md)). Codex and Antigravity CLI are
  not measured.
- **Local lists are free.** `codex debug models`, `agy models` and
  `opencode models` print what each client can run without calling a model.

## Approach

An agent file on disk that is never more than a day old gives the operator the
result he asked for, without work at the moment an agent starts. One scheduled
job per machine chooses for all three budgets, saves that choice on the machine,
and writes it both into the live agent files and into the installed files that a
budget switch copies from. A switch then gives the fresh choice, also offline:
the budget is a setting over one current table, not a return to what was
installed. In a symlink installation those files are the kit's checkout, so the
job refuses it and names the checkout's own refresh command. No client
gets a startup hook, nothing is awaited at a delegation, and with no network the
agents keep the last good models.

The rejected alternative is the first version's design: hooks at session start
and before each delegation in three clients. It needs a mechanism, a trust step
and a native test per client, it can delay or block a start, and it yields the
same models.

The work is ordered so that each step is useful alone:

1. Repair the resolver on the free data and ship current choices.
2. Keep them current on the machine, once a day.
3. Bring in the Codex roles.
4. Bring in the Antigravity CLI roles.

Steps 3 and 4 add no second way of choosing: the same rules, the same catalogue,
the same budgets and the same daily job, with a model name each client accepts.

## Scope

In scope: the resolver and its rules, `/ai-budget`, the installed agent files of
Claude Code, OpenCode, Codex and Antigravity CLI, installation and removal, docs.

Out of scope: Muse Code, which has no kit roles; the reasoning effort of a role;
the model of the session itself; the opt-in router.

## Constraints

- A file the operator edited is never overwritten.
- The daily job is off until it is switched on: the kit is public, and an
  installation must not add a cron line or network traffic by itself.
- Runtime price ceilings stay as they are. The OpenCode medium ceiling for
  `plan` and `orchestrate` is capped separately at $6 per million output tokens,
  the cost of the current selection. The role cap cannot be raised automatically.
- No score is invented, and stale choices are shown with their date.
- No credential and no metered call in steps 1 and 2. They may use a delegation
  on Claude Code that the work's own review needs anyway, which draws on the
  subscription. Steps 3 and 4 spend subscription allowance on tests of their own
  and are named as such.

## Acceptance

- A refresh runs without a key and, at medium, gives `reviewer` on Claude Code
  the highest-scoring Claude model under the ceiling.
- At medium, OpenCode's plan and leads select the highest-scoring eligible
  model at or below $6 per million output tokens. The other roles retain their
  budget ceilings.
- With the daily job on, installed agents of Claude Code and OpenCode name
  models chosen from data at most 25 hours old: 24 for the cache, one for the
  hourly run, while the machine is on and has a network.
- With no network, a malformed answer or a missing cron, every agent file stays
  valid and keeps its last model, and `/ai-budget` shows the age of the choice.
- After a refresh, a budget switch made with no network puts the refreshed choice
  for that budget in place, not the one that was installed.
- On Claude Code one real delegation to `reviewer` shows, in the record of the
  run, that the chosen model answered. On OpenCode the check is that the client
  resolves the agent to the chosen model; an answer from it is a paid call and is
  reported as not verified.
- After steps 3 and 4, a `reviewer` started from a light session on Codex and on
  Antigravity CLI is recorded as running on the model that the common rules
  choose for the budget, and a budget switch and the daily job change it. If the
  client does not allow it, the documentation says so, with the evidence.

## Decisions taken here, open to the operator

- `execute` ranks on `coding_agent_index` with a floor of 55. On Claude Code that
  gives Sonnet 5.6 at every budget. On OpenCode at medium it gives Sonnet 5.6 at
  $10 per million output tokens, against about $4 today. A floor of 50 gives
  instead a $0.25 model with an intelligence score of 38, against 59 for Sonnet 5.6.
  At `low` on OpenCode the $0.25 model is chosen with either floor, because it has
  the best coding score under the $5 ceiling; the refresh marks it below the floor.
  Today's choice there, at about $4, has no score in the free data.
- `plan` and `orchestrate`, on OpenCode only, rank on `intelligence_index`.
  At medium the $6 cap preserves the current price band, with GPT-6.1 Terra
  (intelligence 47, $5) selected from the free catalogue. The `low` budget
  keeps the $5 runtime ceiling and `high` remains uncapped.
