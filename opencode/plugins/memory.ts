/**
 * PA²S memory plugin for OpenCode 2 (Promise plugin API; no `effect` import needed for
 * this plugin's own logic — `ctx.session.hook` and `ctx.event.subscribe` both accept the plain
 * async-function/async-iterable shapes the Promise API defines, confirmed against the installed
 * 2.0.32 source).
 *
 * Two jobs, each against the design contract's M2 OpenCode section:
 *
 * 1. Import at turn end. `session.execution.succeeded`, `.failed` and `.interrupted` are the
 *    only turn-end signals this version offers (no session-end event, and the turn-end hook
 *    exists only from 2.2.1); on each, this calls the kit's own idempotent importer for that one
 *    session. The call is fire-and-forget: nothing here blocks the model or the host's event
 *    loop, and a failure is swallowed (the record still fills at the next `recall` read).
 *
 *    `recall import`/`recall slice` need `--project`: the background service this plugin runs
 *    in has its own cwd (its launch directory, typically the operator's home), not the session's
 *    own working directory, so every call without it failed "not inside a Git repository" (native
 *    defect D2). The session's own directory comes from `ctx.session.get`, never from `ctx.location`
 *    (the plugin's own installation directory, which can differ from the session it is firing for
 *    — one background service can serve more than one project's sessions).
 *
 * 2. After a compaction, give the session its own constraint back without storing a new
 *    operator message or spending an extra turn -- and keep giving it back on EVERY request of
 *    that session from the compaction on, not only the one that follows it (M2 task item 2; the
 *    native round-5 defect D14: the first design delivered once and cleared its own mark, so the
 *    model no longer knew the constraint one turn later). Of the three paths a native probe
 *    found (memory-probes-20261207/opencode/NOTES.txt) — rewriting the next prompt, a synthetic
 *    message at `session.compaction.ended`, and a system part added by the `context` hook — only
 *    the third reaches the model without ever being stored (confirmed: the fixture provider saw
 *    the marker on that one request, and the session's own `session_message` rows never carried
 *    it), so it is still the one this plugin uses; what changed is how long it keeps using it.
 *
 *    opencode/plugins/memory-delivery.js carries the actual per-session state machine (pure,
 *    framework-free, unit-tested without starting a client: tests/test_memory_opencode_delivery.mjs).
 *    It computes the after-compaction text once per compaction — the same bytes are then handed
 *    back on every following request, so a provider can cache the request between two
 *    compactions — and the `delivery` member of this module's own debug log records every one of
 *    those requests, not just the first.
 *
 *    The recompute is armed from the `compaction` hook, not the `session.compaction.ended`
 *    event: the hook runs inline, before the summary request, on the very same call chain the
 *    continuing turn's next `context` hook belongs to; the event arrives through a separate
 *    `ctx.event.subscribe()` consumer loop that can still be mid-iteration when that `context`
 *    hook already fired for a compaction that happened mid-turn. The old one-shot design treated
 *    the event as a second arming of the very same compaction and delivered it twice (native
 *    round-5 defect D16: 4 delivery rows for 2 real compactions); `createCompactionDelivery`'s
 *    own `armFromEvent` only ever arms a session this process has no record of at all, so the
 *    event can no longer re-arm what the hook already delivered for the same compaction.
 *
 *    The store-backed check (`slice compacted`) covers the host's background service restarting
 *    mid-session: this plugin's own in-memory state starts empty again then, even for a session
 *    that already compacted before the restart, so the very first `context` hook call for a
 *    session this process has never seen asks the store once (never once per request) whether a
 *    compaction already exists there.
 *
 * `session.viewed` is read only to decide the installation path above is not a candidate: a
 * `run` prompt and a typed prompt reach the `prompt` hook identically, so this plugin cannot
 * mark either on its own. The database column `session_v2.time_viewed` already carries that
 * fact for the reader (`shared/memory/opencode.py`); this plugin does not duplicate it.
 *
 * Client limit, stated rather than worked around: the text this plugin adds through the
 * `context` hook is never stored by OpenCode itself in any `session_message` row, so the
 * client's own record cannot show it; this plugin's own debug log (`PA2S_MEMORY_DEBUG`) and
 * the store's record of the `recall slice after-compaction` call that produced it are the only
 * evidence it was delivered.
 */
import { spawn } from "node:child_process"
import { appendFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"
import { createCompactionDelivery } from "./memory-delivery.js"

const DEBUG = process.env.PA2S_MEMORY_DEBUG || process.env.MRCALL_MEMORY_DEBUG
function dbg(...args: unknown[]): void {
  if (!DEBUG) return
  try { appendFileSync(DEBUG, JSON.stringify(args) + "\n") } catch {}
}

function recallEntry(): string {
  return join(process.env.PA2S_HOME || (process.env.MRCALL_KIT_HOME ?? join(homedir(), ".config", "pa2s")), "recall")
}

// Milestone review of M3, round 2, finding N1: this had no timeout at all, so a stuck `python3`
// process (the `context` hook's own slice/import call, which this function backs) would hold up
// the model request it precedes indefinitely. Matches `shared/scripts/doc-check.py`'s own
// `MEMORY_SLICE_TIMEOUT` (5s): "a slow `recall` becomes an advisory, never a startup failure" --
// the same bound, the same failure shape (`status: null`, empty `stdout`, exactly what `child.on
// ("error", ...)` already resolves on a spawn failure), applied here too. Overridable only for
// the test that proves the timeout fires (`tests/test_memory_opencode_run_timeout.mjs`); real
// use always gets the 5s default.
export const RUN_TIMEOUT_MS = Number(process.env.PA2S_OPENCODE_RUN_TIMEOUT_MS || process.env.MRCALL_KIT_OPENCODE_RUN_TIMEOUT_MS) || 5000

export function run(args: string[]): Promise<{ status: number | null; stdout: string }> {
  return new Promise((resolve) => {
    const child = spawn("python3", [recallEntry(), ...args], { stdio: ["ignore", "pipe", "ignore"] })
    let stdout = ""
    let settled = false
    const timer = setTimeout(() => {
      if (settled) return
      settled = true
      child.kill("SIGKILL")
      resolve({ status: null, stdout: "" })
    }, RUN_TIMEOUT_MS)
    child.stdout?.on("data", (chunk) => { stdout += chunk })
    child.on("error", () => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve({ status: null, stdout: "" })
    })
    child.on("close", (status) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve({ status, stdout })
    })
  })
}

async function sessionDirectory(ctx: any, sessionID: string): Promise<string | null> {
  try {
    const info = await ctx.session.get({ sessionID })
    const directory = info?.location?.directory
    return typeof directory === "string" && directory ? directory : null
  } catch (error) {
    dbg("sessionDirectory-error", sessionID, String(error))
    return null
  }
}

function importSession(ctx: any, sessionID: string): void {
  dbg("importSession", sessionID)
  sessionDirectory(ctx, sessionID).then((directory) => {
    if (!directory) {
      dbg("importSession-no-directory", sessionID)
      return
    }
    run(["--project", directory, "import", "--client", "opencode", "--session", sessionID, "--budget", "1"])
      .then((r) => dbg("importSession-done", sessionID, r))
      .catch((e) => dbg("importSession-error", sessionID, String(e)))
  })
}

async function checkStoreForCompaction(directory: string, sessionID: string): Promise<boolean> {
  const { status, stdout } = await run(
    ["--project", directory, "slice", "compacted", "--client", "opencode", "--session", sessionID, "--json"])
  if (status !== 0) return false
  try {
    return JSON.parse(stdout).compacted === true
  } catch {
    return false
  }
}

export default {
  id: "pa2s-memory",
  async setup(ctx: any) {
    dbg("setup-start")
    const delivery = createCompactionDelivery()

    ctx.session.hook("compaction", async (input: any) => {
      const sessionID = input.sessionID
      if (sessionID) delivery.armFromHook(sessionID)
    })

    ctx.session.hook("context", async (input: any) => {
      const sessionID = input.sessionID
      if (!sessionID) return
      const directory = await sessionDirectory(ctx, sessionID)
      if (delivery.needsStoreCheck(sessionID) || delivery.needsRecompute(sessionID)) {
        if (!directory) {
          dbg("context-hook-no-directory", sessionID)
          delivery.recordStoreChecked(sessionID, false)
          delivery.recomputed(sessionID, undefined)
        } else {
          if (delivery.needsStoreCheck(sessionID)) {
            delivery.recordStoreChecked(sessionID, await checkStoreForCompaction(directory, sessionID))
          }
          if (delivery.needsRecompute(sessionID)) {
            const { status, stdout } = await run(
              ["--project", directory, "slice", "after-compaction", "--client", "opencode", "--session", sessionID])
            const text = status === 0 ? stdout.trim() : ""
            delivery.recomputed(sessionID, text)
            if (text) dbg("delivery-recomputed", sessionID, text.length)
          }
        }
      }
      const text = delivery.textFor(sessionID)
      if (text) {
        input.system.push({ type: "text", text })
        dbg("delivery", sessionID, text.length)
      }
    })

    // Not awaited: `setup` must return once the hooks and the loop below are registered, or the
    // host would wait on this never-resolving promise before treating the plugin as loaded.
    void (async () => {
      dbg("subscribe-start")
      for await (const event of ctx.event.subscribe()) {
        const sessionID = event?.data?.sessionID
        dbg("event", event.type, sessionID)
        if (!sessionID) continue
        switch (event.type) {
          case "session.execution.succeeded":
          case "session.execution.failed":
          case "session.execution.interrupted":
            importSession(ctx, sessionID)
            break
          case "session.compaction.ended":
            // A fallback only for a session this process holds no record of at all (module
            // docstring): once the `compaction` hook above has armed or delivered for a
            // compaction, this event can never re-arm the same one a second time.
            delivery.armFromEvent(sessionID)
            break
        }
      }
    })()
  },
}
