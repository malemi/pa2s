---
status: completed
---

# The homepage shows the team

[Brief](../briefs/2026-12-30-homepage-shows-the-team.md). The lead writes the
copy, judges every result, closes the documentation and stays free for the
operator. Workers do the run, the fix, the page, the checks and the reviews.

There are two integrations, in this order. The page goes to `main` as soon as it is
approved, and says what is true of the released board. The correction of the board,
the README and the page's new sentences follow together from the branch
`team-homepage`, as one release.

## M1 — The real run

Owner: run worker. Depends on nothing. Done: the first run was usable. Its answer,
about 10 days, comes from a calculation that counts the heat of uranium-239 and
neptunium-239. The two peers were asked one second apart and both worked until
the first replied.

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

## M2 — A visitor's agents can join the board

Owner: run worker for the correction and its proof, lead for closure and release.

The run of M1 used each client's default permissions and worked, but a visitor
would have given up. What it showed, and what has to change:

- **Permission requests.** Codex asked six times and Antigravity CLI twenty-one.
  In Codex's default sandbox the board's folder is read-only, because it is
  outside the project, and every wait was a different command, so no approval
  could be remembered. The skill also tells the agent to report the error
  instead of asking.
- **Getting ready.** Antigravity CLI needed ten minutes to start waiting. The
  skill gives a waiting session several commands and a position to carry from
  one to the next.
- **The end.** The lead never told the others that the work was over, and a
  session that waits only for questions would not have heard it.

The correction:

- Waiting becomes one command that never changes. Without an explicit position,
  `board wait --for-me` makes the session visible to the others and returns the
  oldest message addressed to it that it has not received yet, or waits for one.
  A message sent to a whole client, without a session, counts only from the
  session's first appearance on the board, so a new session never receives an old
  question or an old goodbye. An explicit `--since` keeps its present meaning.
- The skill becomes short for both roles. A peer waits, answers, waits again and
  stops when told that the work is over. The lead finds the waiting peers, asks,
  collects the replies and closes by telling each peer. It addresses questions
  and the end to the exact session. The rules on claims, HOLD, VETO and peer
  messages stay; the lead's message that the work is over is the one peer
  message that ends a wait.
- The skill's description names the request “ask Codex” and tells the client to look
  at the board before it starts that tool itself. Without this, a question that names
  only Codex makes Claude Code 2.1.357 start its own `codex exec`, and the helper that
  is waiting is never asked.
- The skill makes the agent ask its user to run the board command outside the
  sandbox, in the client's own dialog. Codex 0.180.0 remembers one approval for
  all board commands only when they carry the absolute path, without `~` or
  variables, and the agent suggests `<absolute path>/board` as the prefix to
  remember. With `python3` in front, Claude Code 2.1.357 offers to allow every
  Python command. The installed skill is the same file for everyone, so the agent
  takes the path from the skill's own location and uses it in every command.
- The first board command of a session is the bare `<absolute path>/board`, which
  shows a short status and succeeds. The clients offer to remember the text of the
  approved command, and this text begins every later board command. Antigravity
  CLI 1.6.6 forgets an answer for the conversation when a wait ends, so the skill
  and the guide name the lasting answer and how far it reaches.
- The text on which the user and Codex's automatic review decide says that the
  board is a file on this computer, that the other sessions in the project read
  the messages, and that each client sends what it reads to its own model provider.
  It is not worded to lower the number of refusals: after one, Codex asks its user.
- The helper's prompt ends with “You may share this project's code and findings with
  the team.”, because only the user can approve this. Codex's review then refused 1 of
  13 long answers instead of 6 of 13, and six of six sessions declined a question for
  a private file outside the project.
- The installer does not touch any sandbox configuration, and the board folder is
  not made writable inside the sandbox. That would widen it silently, and a
  session waiting inside it looks not ready from outside.

Proof, in a clean installation from the branch, with interactive clients, default
permissions and three clients, on the prompts of the page:

- both peers wait within three minutes of their prompt;
- each client asks at most once for the board. If Antigravity CLI cannot remember the bare
  command, one request for each of its answers is accepted and the page says so;
- once the peers are ready, the user types in the lead's window alone, apart from
  permissions for the peers' own calculations, the exception above, and the answer
  when Codex asks before it sends something that its review refused;
- both peers stop by themselves after the lead's answer.

Regression checks cover the unchanging wait, a message that arrives between two
waits, an old message sent to a whole client, the bare command, and the form of
the commands in the skill's text. They also cover a push that a guard refuses or
that fails while the wait looks, a message that automatic delivery assigned to a
new session, a caller without a registration, a board that a slow disk keeps
locked, and a status inside a sandbox.

An independent reviewer approves the milestone. The lead reconciles the documents
with `doc-end` and `doc-critic`, obtains a separate final review, pushes to
`main`, confirms that the Linux and macOS jobs passed on the exact release commit,
and publishes the new version with the release script.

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
until M2 is released. Done: the page and 10.2.0 are public, and both runs of
acceptance 3 passed at the first attempt ([platform register](../platforms.md)).

- M4 and the page's new sentences describe the corrected board, so they go out in
  one release with M2: `team-homepage` on top of the board's branch, one closure
  with `doc-end` and `doc-critic`, then a separate final review.
- Run the Linux and macOS jobs on the branch after its last change of code, before it
  reaches `main`. Then integrate by fast-forward and push. Both jobs run again on the
  exact release commit, and the release is tagged only after the lead has seen both
  pass there.
- A defect that stops the release tests is corrected at its cause before the tag, after
  a review of its own. There were two. Opening the board was refused when another
  process had just deleted a temporary database file, and `doc-create` took an empty
  `.git` folder above a new project for a project.
- Wait for GitHub Pages, compare the served files with the reviewed ones and repeat
  the browser check on the public site. The repository description is already set.
- Carry out acceptance 3 in full on the page's own steps and prompts: its public
  install command, a clean installation, default permissions, once with three
  clients and once with two. Write what it showed into the record page and the
  platform register, then complete this plan.
- If the public page is broken, correct it, or revert the site commits and check
  the restored page. If the released board command or skill misbehaves, release the
  previous behaviour of both, together with the texts that describe it.
- Remove the scratch workspace and the superseded `reactor-story` branch.
