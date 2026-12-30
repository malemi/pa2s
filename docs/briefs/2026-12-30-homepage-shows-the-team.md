# The homepage shows the team

## Intent

A visitor should understand from the first screen that PA²S makes separately
running coding agents from different providers work on one project as a team.

The [previous homepage](2026-12-30-team-homepage.md) says “Many agents. One
team.” and then tells a handoff story: give a goal, save the decision, resume
tomorrow. The operator read it as a kind of compactor and asked whether PA²S is
only a way to change session. In the operator's words the point is the
collaboration between agents of different providers at the level of the coding
tool, beyond the choice of a model, for which OpenRouter is enough.

The acceptance of that page covered facts, links and controls. It did not ask
what a newcomer understands. Here that question is the main acceptance test.

## What the page says

One idea: complete coding tools from different providers work on the same job at
the same time, check each other, and one of them answers to you.

- **First screen.** It names Claude Code, Codex and Antigravity as one team and
  shows them at work on one serious question. The operator wants the story in
  three or four lines: it is four short captions. Beside them there are only the
  headline, two sentences and the button. The full name, Persistent Agents
  Across Sessions, moves to the footer, because above the headline it tells the
  session story first.
- **The example is a real run.** Three sessions work out for how many days the
  pool of a new nuclear reactor keeps its core cool after a total loss of
  power. The page quotes their recorded messages and links the record, so it
  needs no disclaimer.
- **The difference from OpenRouter.** One tool that can use many models, against
  several whole tools that work on one job, each with its own context, tools and
  subscription.
- **Subscriptions.** In place of one plan that costs three, three that cost one
  bring the tools and the included models of three providers to the same job.
  The page does not say that a small plan includes a provider's best model,
  because that is not always so, and it promises no saving.
- **What holds the team together.** The board, the saved decisions and the
  independent reviews get one line each. Continuity is one of them.
- **Try it.** It says what gets installed. The install command includes the
  board. The prompts are the ones that worked in the recorded run. The first one
  also gives the user's consent to share the project with the team.

GitHub is the other front door. The README opens with a picture that says “Your
agent forgot. We didn't.”, introduces a handoff tool and gives a first command
that installs no board. The repository has no description. All of them tell the
team story afterwards.

## The run and its record

A run is usable when each of the three clients has written on the board, at
least one result has been checked against another agent's, and the final answer
is right. For the design sheet as given a right answer lies between 9 and 12
days and comes from a calculation that counts the heat of uranium-239 and
neptunium-239 and the warming of the water. Leaving that heat out gives about
two days too many. Nobody gives the agents a hint. The page quotes the first
usable run.

The public record holds the prompts, the board messages, the agents' code, the
client versions, the answer, and a note that says which attempt it was and why
any earlier one was not usable. It holds nothing else. Raw transcripts contain the
operator's private instructions, and board entries contain local paths and
session identifiers. A check for private details precedes the first public
commit.

## Constraints

- Keep the visual identity. Use at most 360 visible words, which is ten more for the
  sentence that asks the user's consent, one idea per section, and leave commands,
  options and limits to the guides.
- Claim only what the recorded run or the [platform register](../platforms.md)
  supports, and say where it was tried. Muse Code is not shown as a teammate.
  Name other companies' products in text only, without their logos.
- The installer, the clients and the release process stay as they are, with one
  exception that wins over this rule. A PA²S defect that stops a visitor who
  follows the page's steps is fixed in the product and released. One is known: in
  Codex's default sandbox the board cannot register, wait or ask, because its
  folder is outside the project. In the recorded run Codex asked its user for
  approval each time and took part, so the page may go live before this fix, if
  it tells visitors to approve the board commands. Such a fix never widens a
  client's permissions without asking its user, and board data stays outside the
  repository.

## Acceptance

1. **Strangers understand it.** Three fresh sessions, one per provider, that know
   nothing about PA²S see only screenshots. From the first screen alone, at
   desktop and at phone width, each one says that the product makes coding
   agents from different providers work together, and none describes it mainly
   as a handoff, memory or session tool. From the whole page each one gives the
   page's own contrast with OpenRouter: one tool with many models, several whole
   tools on one job. The previous page failed this test: every reader called it a
   memory or handoff tool, and it never mentions OpenRouter.
2. **The example is true.** The run is usable as defined above and every quote
   matches the record.
3. **It can be repeated.** In a clean installation, with each client's default
   permissions, the page's own steps lead to an answer that uses another
   provider's reply, once with three clients and once with two.
4. **It works.** At 1440, 390 and 320 pixels, without JavaScript and with reduced
   motion, the story stays complete and readable, nothing overflows sideways,
   every copy button copies the exact text and every link resolves.
5. **GitHub says the same.** The README's opening, picture and first command pass
   the same reading, and the repository description is live.
6. **It is live.** The public site serves the reviewed file.

## Assumptions

- The visitor already uses one coding agent in a terminal and has, or can get,
  a second one.
- The three clients can work together on Linux today. The recorded run
  establishes it.
