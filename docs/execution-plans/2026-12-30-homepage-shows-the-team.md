---
status: active
---

# The homepage shows the team

[Brief](../briefs/2026-12-30-homepage-shows-the-team.md). The lead writes the
copy, judges every result, closes the documentation and stays free for the
operator. Workers do the run, the fix, the page, the checks and the reviews.

There are two integrations, in this order. The correction for Codex goes to
`main` from its own branch, with this plan and its brief but no page commit, and
is released. The page follows from the branch `team-homepage`, rebased on that
release.

## M1 — The real run

Owner: run worker. Depends on nothing.

- Three terminals in one small Git project: Claude Code as lead, Codex and
  Antigravity CLI. They get only the prompts that the page will show. The first
  usable run, as the brief defines it, is the one quoted. At most three runs;
  every attempt is recorded.
- The lead compares the answer with the independent calculation.
- Done when the record holds prompts, messages, times, code and versions, and
  shows whether the two peers worked at the same time.
- If no run is usable, or the peers worked one after the other, find the cause
  first. A defect of PA²S goes into M2 and the run is repeated on the corrected
  version. A mistake of the agents sends the prompts back to the lead, who
  changes them, starts a new series and says so in the record. The page says
  that they work at the same time only if the record shows it.

## M2 — A visitor's Codex can join the board

Owner: run worker for the correction and its proof, lead for closure and release.
Depends on M1 for the prompts.

- Cause: the board's folder is outside the project, so Codex's default sandbox
  makes it read-only, and the `board` skill tells the agent to report the error.
- The skill makes Codex ask its user to run the board command outside the sandbox,
  in the client's own dialog. Codex 0.180.0 remembers one approval for all board
  commands only when they carry the absolute path, without `~` or variables, and
  the agent suggests `python3 <absolute path>/board` as the prefix to remember.
  The installed skill is the same file for everyone, so it tells the agent to
  print that path once and to use it in every command. The installer does not
  touch the sandbox configuration.
- The board folder is not made writable inside the sandbox. That would widen the
  sandbox silently, and a session waiting inside it looks not ready from outside.
- Check the same steps with the default permissions of Claude Code and
  Antigravity CLI, and fix what stops them in the same way.
- Proof: a clean installation from the branch, interactive clients, default
  permissions, three clients. It passes only if, once the peers are prepared, the
  user types in the lead's window alone. A regression check rejects `~` and
  variables in the skill's commands and requires the prefix instruction.
- An independent reviewer approves the milestone. The lead reconciles the
  documents with `doc-end` and `doc-critic`, obtains a separate final review,
  pushes to `main`, confirms that the Linux and macOS jobs passed on the exact
  release commit, and publishes a patch version with the release script.

## M3 — The page

Owner: site worker. Depends on M1 for every quote and prompt. M2 may change the
words that announce the permission request.

- Replace the body of [the homepage](../index.html). Order: first screen with the
  three names and the run; whole tools compared with models, including the
  subscriptions; what holds the team together; try it.
- The run is a scene of three windows with four numbered captions. Its complete
  final state is in the HTML. Motion only replays it, starts once, can be
  repeated by the visitor and respects reduced motion.
- Publish the record defined in the brief with the site and link it from the
  scene. Check it for private details before the commit. Compare every quote on
  the page with the published record, character by character.
- Move what leaves the page to the guide only when the guide lacks it.
- Verify in Chromium at 1440, 390 and 320 pixels, with and without JavaScript and
  with reduced motion: story, visible words, overflow, contrast, links, exact
  clipboard text.
- Run the cold-reader panel on the first screen at desktop and phone width and on
  the whole page. A failed reading sends the page back to the copy, not to the
  readers.

## M4 — The front door on GitHub

Owner: site worker. Depends on the wording settled in M3.

- The README opening, its picture and its first command, the opening of
  [the visual tour](../pa2s.md) and the repository description introduce the team
  first and continuity as one of its supports. The panel reads the README's first
  screen too.
- An independent reviewer approves M3 before its publication and M4 before its own.

## M5 — Closure and publication

Owner: lead. The page goes public as soon as M3 is approved. In M1, on 10.0.0 and
the maintainer's installation, both helpers joined the board and the lead used
their answers, after their user approved each board command. The page says so
until M2 is released. Everything below depends on that release.

- Rebase `team-homepage` on `main` after the release.
- Carry out acceptance 3 in full on the page's own steps and prompts: its public
  install command, a clean installation, default permissions, once with three
  clients and once with two.
- Reconcile the documentation, run `doc-end` with `doc-critic`, then a separate
  final review.
- Integrate by fast-forward, push, wait for GitHub Pages, compare the served files
  with the reviewed ones and repeat the browser check on the public site. Set the
  repository description and read it back from GitHub.
- If the public page is broken, correct it, or revert the site commits and check
  the restored page. If the released skill misbehaves, release its previous text.
- Remove the scratch workspace and the superseded `reactor-story` branch.
