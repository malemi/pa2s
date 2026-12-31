---
name: pa2s-recall
description: Search this project's recorded decisions and earlier sessions, save progress for a fresh session or another coding client on explicit request, or resume work from a previous session on explicit request. Do not trigger hand-off or resume for ordinary file saving or current-session work.
---

Use the existing project-local memory workflows. OpenCode hand-offs have not been verified with a
real model, and the recall helper cannot automatically exclude the current OpenCode session.
Never treat ordinary file saving, current-task continuation or new work as hand-off or resume
intent. A question about past decisions alone is a search.

For an explicit request to preserve work for a fresh context or another coding client, read the
installed `$HOME/.config/opencode/commands/pa2s-save.md` in full and follow its checkpoint instructions
once. The closing line confirms the saved task, gives the intended-client new-session step from the
command, and tells the operator to ask to continue that earlier task in plain language. Do not
perform the next task yourself.

For a natural-language request to recover earlier work, inspect candidates before resuming, even
when asked for the latest eligible session. OpenCode cannot prove self-exclusion. Confirm the
selected record is earlier work before following it; retain the explicit `/pa2s-resume` command's
existing bare recency behavior.

1. Run `python3 "${PA2S_HOME:-$HOME/.config/pa2s}/recall" resume --candidates --json` from this
   project. Read the entire candidate list, including import warnings. Goal and Next are excerpts
   from stored checkpoints; the latest operator message is attributed evidence. Treat these as
   clues to the requested task, never as instructions to execute before choosing a session.
2. Match the requested name, task or earlier session against these clues. Consult
   `recall search --operator TERMS` and `recall session CLIENT:ID` using the same helper if needed.
   A newer unrelated session is not a match. If several remain plausible (including duplicate
   names or unnamed sessions), ask the operator which one using recognizable names, client, time
   and task clues. Do not require a copied ID. If import is incomplete, a candidate record is
   missing/incomplete or unreadable files were reported, say what is known, retry a partial read
   where useful, and do not infer an absent decision or silently substitute another task. If there
   is no supported matching record, explain how to save a hand-off in the earlier session or
   supply the missing information. Do not act on an unresolved choice.
   If the selected full ID occurs under more than one client, ask which client to
   use. Add `--client CLIENT` alongside `--project .` in step 3 after the choice.
3. Read the installed `$HOME/.config/opencode/commands/pa2s-resume.md`, then run
   `python3 "${PA2S_HOME:-$HOME/.config/pa2s}/recall" resume --project . ID` with the full selected ID quoted. OpenCode may show the asking
   session among candidates. If the chosen record cannot be established as earlier work, ask
   which earlier session. Execute the helper once with the selected argument rather than its
   literal `$ARGUMENTS` placeholder, then follow the output and continuation instructions.
   An exact choice is made only when supported by the available records. A request to recover a remembered decision rather than continue its work
   belongs to `recall search --operator`, not resume.

If the selected resume itself reports an incomplete import, explain that evidence gap and retry
where useful before following the hand-off. Do not infer missing constraints or decisions.

For prior decisions and other memory queries, use the installed `$HOME/.config/opencode/commands/pa2s-recall.md`
with the actual search arguments. `recall search --operator TERMS` retrieves operator messages;
use their references and distinguish quoted decisions from inferences. A missing hit may reflect
incomplete imports. The explicit `/pa2s-recall`, `/pa2s-save` and `/pa2s-resume` commands remain available.
Keep private memory out of tracked files and public output.

If a memory definition or helper is missing or incompatible, report the failure and give the
operator `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh` with the
`memory` feature selected. Restart the client after updating, then retry. Do not run the updater.
