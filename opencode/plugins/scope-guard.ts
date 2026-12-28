/**
 * PA²S scope guard plugin for OpenCode 2 (default definition: `{id, setup}`, the shape
 * OpenCode 2 requires to load a plugin at all — the earlier `({directory}) => ({...})` export this
 * file used to carry never loads there,
 * docs/known-issues-and-solutions.md#opencode-2-refuses-a-plugin-that-has-no-default-definition).
 *
 * A native probe (2026-12-09, against the installed 2.5.0 binary, isolated home, local fixture
 * provider, no model spend) answered the open question in docs/harness-backlog.md: does OpenCode 2 give a plugin a
 * point before a file mutation? It does. A `setup`-based plugin gets `ctx.tool.hook` from the
 * Promise plugin API, and `ctx.tool.hook("execute.before", handler)` runs the handler before the
 * engine's own `Tool.execute`; throwing from it blocks the mutation. The probe drove a real
 * `write` tool call through the engine (not a direct call into this file) and confirmed: the
 * hook fires with the tool's real arguments before the file exists, throwing inside it leaves
 * the target file absent on disk, and a call the handler does not throw on lands normally.
 *
 * The pre-mutation event carries `{tool, sessionID, agent, messageID, id, input}`; `input` is
 * the tool's own call arguments, already parsed. The same probe found that both `write` and
 * `edit` name the target file's argument `path`, not `filePath` or `file_path` as this file's
 * bridge previously assumed for both — the engine's own validation error for a call missing it
 * read "Invalid arguments for tool \"write\": - path: Missing key" and, for edit, "- path: Missing
 * key" alongside the expected `oldString`/`newString`. `edit`'s `oldString`/`newString`/
 * `replaceAll` and `apply_patch`'s `patchText` matched what the bridge already expected
 * (confirmed against the installed binary's own strings, not just inferred).
 *
 * `messageID` is stable across every tool call inside one assistant turn (confirmed: two `write`
 * calls emitted in the same turn carried the same `messageID` and different `id`), which is a
 * better turn proxy than OpenCode 1's call-scoped id; `turn_id` here prefers it.
 *
 * The directory a mutation belongs to is resolved per call through `ctx.session.get`, never
 * trusted from `ctx.location.directory` captured once at plugin setup: this is the same
 * precaution opencode/plugins/memory.ts documents as native defect D2 — the background service
 * that hosts this plugin can serve sessions from more than one project, so a path resolved
 * against the plugin's own load-time directory can silently be wrong for a session from another
 * project the same process also serves.
 *
 * `ctx.tui` does not exist in this API: an isolated probe that dumped the actual `ctx` object a
 * `setup` plugin receives on the installed 2.5.0 binary found no `ui`, `tui`, or `client` key at
 * all, and found that its `event` key exposes only `subscribe`, never `publish` — so this plugin
 * kind has no way to raise the client's `tui.toast.show` notice either, even though that event
 * type and its handler both exist in the binary. Unlike the OpenCode 1 plugin this file used to
 * be, an allowed mutation cannot carry follow-up model context through any such channel; the
 * first denial remains in conversation context, same as before.
 *
 * OpenCode 1 compatibility: unverified, not kept. The installed OpenCode 1.17.18 binary
 * (`~/.opencode/bin/opencode.bin`) was probed the same way, isolated home; `opencode run` hung
 * before reaching plugin loading or session creation regardless of the plugin's shape, for a
 * reason this session did not track down and that is unrelated to this change. Whether OpenCode 1
 * loads a default-definition plugin, and whether its `write`/`edit` tools use the same argument
 * keys, stayed unestablished either way; this file no longer claims OpenCode 1 support.
 */
import { spawnSync } from "node:child_process"
import { existsSync } from "node:fs"
import { dirname, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const BRIDGE = String.raw`
import importlib.util, json, sys
from pathlib import Path

core_path = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("pa2s_scope_guard", core_path)
if spec is None or spec.loader is None:
    raise RuntimeError("cannot load scope-guard core")
core = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = core
spec.loader.exec_module(core)
request = json.load(sys.stdin)
operation = request.get("operation", "decide")
if operation == "close":
    core.close_session("opencode", request["session_id"])
    print("{}")
    raise SystemExit(0)
tool = request["tool"]
args = request["args"]
cwd = Path(request["cwd"])
session = request["session_id"]
turn = request.get("turn_id", "")
if tool == "write":
    # OpenCode 2's real write tool names the target "path" (native probe 2026-12-09); the two
    # older keys are kept only as a defensive fallback, never confirmed against any real client.
    path = core.canonical_path(args.get("path", args.get("filePath", args.get("file_path", ""))), cwd)
    content = args.get("content")
    if not isinstance(content, str):
        raise core.ScopeGuardError("write payload has no string content")
    mutations = [core.Mutation(path, "write", content)]
elif tool == "edit":
    # Confirmed the same way as "write" above: a call built without "path" is rejected with
    # "Invalid arguments for tool \"edit\": - path: Missing key".
    path = core.canonical_path(args.get("path", args.get("filePath", args.get("file_path", ""))), cwd)
    preimage = path.read_text(encoding="utf-8")
    old = args.get("oldString", args.get("old_string"))
    new = args.get("newString", args.get("new_string"))
    if not isinstance(old, str) or not isinstance(new, str):
        raise core.ScopeGuardError("edit payload needs string oldString and newString")
    postimage = core.apply_edit(preimage, old, new, args.get("replaceAll", args.get("replace_all")) is True)
    mutations = [core.Mutation(path, "edit", postimage)]
elif tool == "apply_patch":
    patch = args.get("patchText", args.get("patch", ""))
    if not isinstance(patch, str) or not patch:
        raise core.ScopeGuardError("apply_patch payload has no patchText")
    mutations = core.parse_apply_patch(patch, cwd)
else:
    print("{}")
    raise SystemExit(0)
decisions = [core.decide("opencode", session, mutation, full_attestation=False, turn_id=turn) for mutation in mutations]
protected = [decision for decision in decisions if decision.action != "ignore"]
denied = [decision for decision in protected if decision.action == "deny"]
selected = denied or protected
print(json.dumps({
    "action": "deny" if denied else ("allow" if protected else "ignore"),
    "message": "\n\n".join(decision.message for decision in selected if decision.message),
    "context": "\n\n".join(dict.fromkeys(decision.context for decision in protected if decision.context)),
}, separators=(",", ":")))
`

type BridgeResult = { action?: "ignore" | "allow" | "deny"; message?: string; context?: string }

const MUTATING_TOOLS = new Set(["write", "edit", "apply_patch"])

function corePath(): string {
  const override = process.env.PA2S_SCOPE_GUARD_CORE || process.env.MRCALL_SCOPE_GUARD_CORE
  if (override) return override
  const here = dirname(fileURLToPath(import.meta.url))
  const installed = resolve(here, "..", "scope_guard.py")
  const repository = resolve(here, "..", "..", "shared", "scripts", "scope_guard.py")
  return existsSync(installed) ? installed : repository
}

function runBridge(request: Record<string, unknown>): BridgeResult {
  const child = spawnSync("python3", ["-c", BRIDGE, corePath()], {
    input: JSON.stringify(request),
    encoding: "utf8",
  })
  if (child.status !== 0) {
    const detail = child.stderr.trim() || child.error?.message || `python bridge exited ${child.status}`
    throw new Error(`Scope guard failed closed: ${detail}`)
  }
  return JSON.parse(child.stdout || "{}") as BridgeResult
}

async function sessionDirectory(ctx: any, sessionID: string): Promise<string | null> {
  try {
    const info = await ctx.session.get({ sessionID })
    const directory = info?.location?.directory
    return typeof directory === "string" && directory ? directory : null
  } catch {
    return null
  }
}

export default {
  id: "pa2s-scope-guard",
  async setup(ctx: any) {
    ctx.tool.hook("execute.before", async (input: any) => {
      if (!MUTATING_TOOLS.has(input.tool)) return
      const sessionID = input.sessionID
      if (!sessionID) throw new Error("Scope guard failed closed: OpenCode supplied no sessionID")
      const directory = (await sessionDirectory(ctx, sessionID)) ?? ctx.location?.directory
      if (!directory) throw new Error("Scope guard failed closed: could not resolve the session's own directory")
      const decision = runBridge({
        tool: input.tool,
        args: input.input,
        cwd: directory,
        session_id: sessionID,
        // messageID is stable across every tool call inside one assistant turn (native probe
        // 2026-12-09); it is the strongest turn proxy this hook exposes.
        turn_id: input.messageID || input.id || "",
      })
      if (decision.action === "deny") throw new Error(decision.message || "Scope guard denied this mutation")
      // ctx.tui does not exist in this API (module docstring); an allowed mutation cannot carry
      // follow-up model context the way OpenCode 1's client.tui did. The first denial remains in
      // conversation context.
    })

    void (async () => {
      for await (const event of ctx.event.subscribe()) {
        if (event?.type !== "session.deleted") continue
        const sessionID = event?.data?.sessionID || event?.data?.info?.id
        if (sessionID) runBridge({ operation: "close", session_id: sessionID })
      }
    })()
  },
}
