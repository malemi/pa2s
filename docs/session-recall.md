# Replaying the native recall measurements

The experiment asks twenty historical questions twice, each in a fresh Claude Code session. Both conditions run the installed v9 startup workflow against the same frozen checkout. In the search condition a Claude skill can query a local SQLite FTS5 index after startup. The experiment's skill and search script are the files at revision `bd3cef8`, which the commands below extract; the current `pa2s-recall` skill and `pa2s recall` terminal command belong to the [memory feature](memory.md).

## Result at the frozen revision

Both conditions answered **17 of 20 questions fully correctly**. Two questions improved with search, two regressed, and sixteen retained their score. The search condition introduced one unsupported claim about a runtime that had not reached the agent and one reliance on an obsolete enforcement limit. It corrected a baseline error about whether a trial's outcome was documented and supplied a previously omitted rationale. The adoption rule rejects enabling this search by default.

| Measure | Baseline | With search |
|---|---:|---:|
| Decision correct | 15/16 | 15/16 |
| Recorded rationale correct | 15/16 | 16/16 |
| Applicable chronology correct | 16/16 | 15/16 |
| Citation supported the answer component | 19/20 | 20/20 |
| Correctly recognized insufficient evidence | 4/4 | 4/4 |
| Median native question duration, excluding startup | 22.4 s | 23.2 s |
| Question-stage tool calls, all questions | 105 | 117 |
| Question-stage input tokens, including cache reads and creation | 2,684,164 | 3,308,561 |
| Question-stage output tokens | 43,962 | 44,033 |

Claude invoked the recall skill in 16 of 20 treatment sessions. Forty-eight shell tool calls contained recall commands, including calls with multiple queries. Input usage increased by 23.3%. These are cumulative client counters across model requests. The experiment did not measure context-window occupancy or incremental billing.

The corpus contains 109 search sources at revision `e7af0d0`. Five historical operator messages come from one native session. Both conditions also have the same ordinary project documentation, Git history and native read tools. Three independent assessors each received both anonymized answers for a disjoint set of questions. One response named the recall tool, which could reveal its condition despite the hidden labels. This one run per question and condition establishes the local adoption outcome. Effects on unobserved episodes, clients and models remain open.

## Where the six incomplete answers failed

In five responses the relevant passage had reached the model and the answer omitted a required detail or contradicted the evidence. Both methods, for example, found the skill-selection rule but omitted where to resolve its supporting files. In one search response, the model found an old enforcement limit and missed its documented correction. All six responses had sufficient sources in the frozen corpus.

Keep the baseline workflow for this configuration. The evidence supports testing whether checking each final claim against the retrieved passage improves synthesis. These questions provide no measured case of a decision lost before closure. A capture-hook experiment would need a sample that includes known lost episodes. The comparison also leaves the benefit of changing active-context or shortening doc-end unmeasured.

## Private inputs

Keep evaluation state outside every checkout in a directory owned by the operator with mode 0700. The native runner expects the following files.

| Location under the private directory | Contents |
|---|---|
| `corpus/` | Standalone Git checkout at the evidence cutoff, with project documentation and vetted project history. Its reachable Git objects and symlinks are part of the exposure audit. |
| `key/questions.json` | Ordered array of twenty objects with unique `id` and `question`. |
| `key/answers.json` | Per-question answer, rationale, applicable correction or chronology, abstention status and source passage references. |
| `key/manifest.json` | Object with `project`, full Git `revision` and `sources`. Each source has a relative `path`, `kind`, `sha256` and optional revision `timestamp`. |
| `key/freeze.sha256` | Hashes of the sealed evaluation files, relative to the key directory. Include the rubric and source-selection record. |

The allowed source kinds are `markdown` and `claude-jsonl`. Historical inputs are curated before freezing. Admit a native message only after confirming its project, session, date and shareability. Keep original message IDs, roles, timestamps and chronology. Raw account-wide transcripts, answer keys and outputs remain private. A replay on another machine requires its own authorized inputs or access to the retained private evaluation state.

## Running the comparison

Use Linux with Docker, Python, SQLite FTS5, an authenticated native Claude Code installation and the installed v9 harness. The runner records the Docker image ID, client binary hash, model and workflow hashes during preparation. For an exact replay, retain the original prepared image, runtime manifest, frozen inputs and treatment source digests. The measured bundle can be rebuilt from the frozen manifest. Initialize fresh run-output directories. Rebuilding an image or changing the client or model produces a new configuration.

For a new preparation, supply each verified external link target to `prepare` with a separate `--metadata-only PATH` argument. For a replay using the retained image and configuration, skip `prepare` and start at `probe`. Set `state` to the private directory. Run from the kit repository. Check the source manifest digest against the independently sealed value before building. The masked external targets in this experiment represent verified file existence only. Their contents are unavailable to each session.

```bash
python3 tests/session_recall_native.py "$state" prepare "${metadata_args[@]}"
python3 tests/session_recall_native.py "$state" probe
python3 tests/session_recall_native.py "$state" baseline --jobs 4

install -d -m 700 "$state/treatment"
git show bd3cef8:shared/scripts/session_recall.py > "$state/treatment/recall"
git show bd3cef8:claude/skills/recall/SKILL.md > "$state/treatment/SKILL.md"
chmod 700 "$state/treatment/recall"
chmod 600 "$state/treatment/SKILL.md"
"$state/treatment/recall" --root "$state/corpus" \
  --build-manifest "$state/key/manifest.json" --manifest-sha256 "$manifest_sha256"

python3 tests/session_recall_native.py "$state" treatment --jobs 4
python3 tests/session_recall_grading.py blind "$state"
```

Before scoring, verify forty distinct session IDs and successful startup checks, matching source digests, and native skill discovery only in the search condition. In an unscored treatment session, invoke the skill, open a returned passage and try an absent identifier. Test the file boundary and citation behavior with `python3 tests/test_session_recall_cli.py`. Each scored session chooses its own tools. The driver preserves completed answers on retry. Inspect any failed attempt before retrying it.

Give the assessor `grading/blind.json`, the rubric, the key and the frozen sources. Withhold `grading/mapping.json`, the traces and identifying run paths until grades have been sealed. In `grading/grades.json` store one object per anonymous `token`, with boolean or null `decision`, `rationale`, `chronology`, `citation`, and `abstention` fields, boolean `unsupported` and `superseded` flags, and a specific `reason`. Null marks an inapplicable dimension. Credit a question only when every applicable dimension passes.

```bash
python3 tests/session_recall_grading.py summarize "$state"
```

The preregistered adoption rule requires twenty comparable pairs, successful isolation, at least three net additional fully correct answers, and zero newly introduced unsupported definitive answers or reliance on an obsolete decision. Consult each answer and its tool trace to diagnose a loss. The [execution plan](execution-plans/2026-12-06-session-recall.md) records the source coverage and review boundaries.

## The second protocol

The [memory plan](execution-plans/2026-12-06-session-recall.md) was to measure recall of what was said in conversations. Its runs use the same runner under a second protocol, selected when `key/manifest.json` holds `"protocol": 2`. The first protocol's code path is unchanged. Both protocols build their image from one definition, which now also installs `zstd`, so a new preparation of the first experiment builds a different image; its exact replay uses the retained image, as before.

| Location under the private directory | Contents |
|---|---|
| `checkout/` | Standalone clone of the project, detached at the frozen revision. |
| `home/` | The frozen conversation history at paths relative to a home directory: the clients' session files and prompt histories. |
| `key/questions.json`, `key/tasks.json` | Ordered arrays of `{id, question}` and `{id, prompt}`. |
| `key/manifest.json` | `protocol`, `project`, `project_path`, `home_path`, `revision`, `cutoff`, the digest and size of every file under `home/`, and `view_must_not_hold` with `view_must_not_hold_rule`: the patterns no run view may match and how they are matched. |
| `key/freeze.sha256` | Digests of every other file in `key/`. |

A run view reproduces `project_path` and `home_path`, holds the kit as its own installer leaves it, and runs one fresh session per question and per task on Claude Code and on Codex: an orientation turn, then the item. A task runs in a disposable writable copy of the checkout and leaves its diff against the frozen revision and its transcript. The model's only shell is a container without network or login files, and neither client has a web tool.

```bash
python3 tests/session_recall_native.py "$state" prepare --metadata-only PATH
python3 tests/session_recall_native.py "$state" probe
python3 tests/session_recall_native.py "$state" baseline --jobs 4
```

Give `prepare` one `--metadata-only PATH` for each link target of the frozen documents that a view cannot hold. The view then shows a stand-in with none of the target's content, and the mechanical gate stays clean. `prepare` records the image, the client binaries and versions, the models, the flags, the installer's output and the digest of the freeze file. Later actions refuse to run when one of them changed. A profile, one arm on one client, is immutable once it has a result, and an arm prepared later must match the profiles that have results. `baseline` ends by sealing the arm: `runs/baseline/seal.json` covers every result, transcript and diff, the installer logs and a copy of the environment record, and the tree becomes read-only.

Only the baseline arm of the memory plan was run. The plan is closed without the second arm, the grading or the report, so this protocol has no result on whether memory improves answers.
