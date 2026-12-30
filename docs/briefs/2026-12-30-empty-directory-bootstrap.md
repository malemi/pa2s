# Start documentation in an empty directory

An operator asking for doc-create in an empty directory should be able to
finish setup in the same conversation. Offer the directory basename as the
project name, allow a different title, and confirm local Git initialization
and the first README.md commit. A real operator terminal prompts directly.
An agent without one asks in chat and passes the answers to the same script.

Only a confirmed, empty, independent directory qualifies. A refusal, missing
answer or invalid name leaves it untouched. Preserve existing repositories,
including unborn branches, nested directories and nonempty folders. Neither
rename the directory nor create a remote. Use the existing Git identity and
policies. Explain failures and recovery without deleting user data.

Success means a local main branch with one initial commit containing only
the named README, followed by ordinary doc-create, including its verified v9
layout and real baseline. Initialization is separate from migration rollback.
Verify terminal and chat inputs, refusal paths and the installed user journey.
The existing migration and upgrade contracts remain intact.
