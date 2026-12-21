import { execFile } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { promisify } from 'node:util'
import { repoRoot, runtimeDirectory } from './keeplane'

const run = promisify(execFile)

function environment() {
  const values: Record<string, string> = {}
  for (const line of readFileSync(join(runtimeDirectory(), '.env'), 'utf8').split('\n')) {
    const at = line.indexOf('=')
    if (at > 0) values[line.slice(0, at)] = line.slice(at + 1)
  }
  return { ...process.env, ...values }
}

/** `docker compose` against the running preview, with the files and profile up.py started it with. */
export async function compose(...args: string[]) {
  try {
    const result = await run('docker', [
      'compose', '--env-file', join(runtimeDirectory(), '.env'),
      '-f', join(repoRoot, 'compose.yaml'), '-f', join(repoRoot, 'deploy/local/runtime.yaml'),
      '--profile', 'runtime', ...args,
    ], { cwd: repoRoot, env: environment(), timeout: 120_000 })
    return result.stdout
  } catch (error) {
    // Report which command failed and its exit status only: compose output can carry settings.
    const code = (error as { code?: unknown }).code
    throw new Error(`docker compose ${args.join(' ')} failed (exit ${String(code)})`)
  }
}

/** A fault: freeze the app. Requests sent while it is frozen wait in the socket until it resumes. */
export const pauseApp = () => compose('pause', 'app')
export const resumeApp = () => compose('unpause', 'app')
