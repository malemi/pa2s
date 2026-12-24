---
description: Turn on or off the reminder that sends the operator's session to the documents and to workers.
allowed-tools: Bash(python3 *)
---
# Lead reminder

Run this with the operator's argument, `on`, `off` or `status` (no argument means `status`), and report what it prints:

`python3 ~/.config/mrcall-ai-kit/verification-warnings/register.py claude ACTION --notice lead-reminder`

When on, a session that has made 20 tool calls itself, or taken in 60,000 characters of their output, without handing work to a worker is reminded once per operator message to open the document the index names and to give the rest to a worker. It only advises. Workers and headless runs never receive it.
