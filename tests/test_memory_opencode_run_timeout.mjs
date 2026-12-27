// Milestone review of M3, round 2, finding N1: the OpenCode plugin's own `run()` -- what the
// `context` hook calls, synchronously, before every model request, to import and slice -- had no
// timeout at all, so a stuck `python3` process would hold up the model request it precedes
// indefinitely. Proves the fix: `run()` kills a genuinely hung process and resolves within its
// own bound instead of hanging forever, and still resolves normally, with the real stdout, for
// an ordinary fast call.
//
// `MRCALL_KIT_OPENCODE_RUN_TIMEOUT_MS` shortens the bound for this test alone; real use always
// gets the 5s default (`memory.ts`'s own `RUN_TIMEOUT_MS`).
//
// Run: node --experimental-strip-types tests/test_memory_opencode_run_timeout.mjs
import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync, chmodSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

delete process.env.PA2S_OPENCODE_RUN_TIMEOUT_MS
delete process.env.PA2S_HOME
process.env.MRCALL_KIT_OPENCODE_RUN_TIMEOUT_MS = '500'

const work = mkdtempSync(join(tmpdir(), 'opencode-run-timeout-'))

const hangingEntry = join(work, 'recall-hang')
writeFileSync(hangingEntry, 'import time\ntime.sleep(60)\n')

const fastEntry = join(work, 'recall-fast')
writeFileSync(fastEntry, 'import sys\nprint("fast-stdout")\n')

const legacy = await import('../opencode/plugins/memory.ts')
assert.equal(legacy.RUN_TIMEOUT_MS, 500, 'the legacy env override remains supported')
process.env.PA2S_OPENCODE_RUN_TIMEOUT_MS = '200'
const { run, RUN_TIMEOUT_MS } = await import('../opencode/plugins/memory.ts?canonical')

assert.equal(RUN_TIMEOUT_MS, 200, 'the env override must take effect for this test')

// A genuinely hung process: kill it and resolve within the bound, never hang the caller.
{
  process.env.MRCALL_KIT_HOME = work
  writeFileSync(join(work, 'recall'), 'import time\ntime.sleep(60)\n')
  const started = Date.now()
  const result = await run(['status'])
  const elapsed = Date.now() - started
  assert.equal(result.status, null, 'a killed process must resolve with status: null, the same shape a spawn error already uses')
  assert.equal(result.stdout, '')
  assert.ok(elapsed < 2000, `must resolve near the 200ms bound, not wait for the real 60s sleep (took ${elapsed}ms)`)
  assert.ok(elapsed >= 150, `must not resolve before the bound either (took ${elapsed}ms)`)
}

// An ordinary fast call still resolves normally, with its real stdout, well under the bound.
{
  process.env.PA2S_HOME = work
  process.env.MRCALL_KIT_HOME = join(work, 'missing')
  writeFileSync(join(work, 'recall'), 'import sys\nprint("fast-stdout")\n')
  const started = Date.now()
  const result = await run(['status'])
  const elapsed = Date.now() - started
  assert.equal(result.status, 0)
  assert.equal(result.stdout.trim(), 'fast-stdout')
  assert.ok(elapsed < 200, `an ordinary fast call must not be delayed by the timeout machinery (took ${elapsed}ms)`)
}

console.log('A hung python3 process is killed and resolved within the bound: passed.')
console.log('An ordinary fast call still resolves normally, with its real stdout: passed.')
