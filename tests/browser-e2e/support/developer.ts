import { spawn } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, request, type APIRequestContext } from '@playwright/test'
import { base, change, repoRoot } from './keeplane'
import { markKeyAccepted } from './models'

// A developer at their own machine: a user the admin made, signed in with the
// real `keeplane login --device` (the code approved on another browser) and
// adding a provider key with the real `keeplane keys set`. The CLI is the
// source-tree one run by the runner's python3. A key is made here, sent to the
// command on its standard input and to the fixture provider as a hash, and is
// never printed, returned or put in an assertion.

const CLI = join(repoRoot, 'components/cli/keeplane.py')

function hidden(html: string) {
  const fields: Record<string, string> = {}
  for (const tag of html.match(/<input[^>]*>/g) ?? []) {
    if (!/type="hidden"/.test(tag)) continue
    const name = /name="([^"]*)"/.exec(tag)?.[1]
    if (name) fields[name] = (/value="([^"]*)"/.exec(tag)?.[1] ?? '').replace(/&amp;/g, '&').replace(/&quot;/g, '"')
  }
  return fields
}

export class Developer {
  readonly username: string
  readonly password = randomBytes(24).toString('hex')
  private keys: string[] = []
  private id = ''
  private home = mkdtempSync(join(tmpdir(), 'keeplane-dev-'))
  private profile = join(this.home, 'account')

  constructor(username: string) {
    this.username = username
  }

  async create(admin: APIRequestContext) {
    const response = await change(admin, 'POST', '/api/users', { username: this.username, role: 'developer', password: this.password })
    expect(response.status(), 'creating the developer').toBe(201)
    this.id = (await response.json()).id
  }

  private run(args: string[], stdin?: string, onLine?: (line: string) => void): Promise<number> {
    mkdirSync(this.profile, { recursive: true, mode: 0o700 })
    const env = { PATH: process.env.PATH ?? '', LANG: 'C.UTF-8', HOME: this.home, PYTHONUNBUFFERED: '1' }
    return new Promise((resolve, reject) => {
      const child = spawn('python3', [CLI, ...args, '--profile', this.profile], { env, stdio: ['pipe', 'pipe', 'pipe'] })
      let pending = ''
      child.stdout.on('data', chunk => {
        pending += chunk.toString()
        const lines = pending.split('\n')
        pending = lines.pop() ?? ''
        for (const line of lines) onLine?.(line)
      })
      child.stderr.resume()
      const timer = setTimeout(() => { child.kill(); reject(new Error('the keeplane command timed out')) }, 120_000)
      child.on('error', () => { clearTimeout(timer); reject(new Error('the keeplane command could not start')) })
      child.on('close', code => { clearTimeout(timer); resolve(code ?? 1) })
      child.stdin.end(stdin ?? '')
    })
  }

  /** `keeplane login --device`, with its code approved by this developer in another browser. */
  async signIn() {
    let approved: Promise<Error | null> | null = null
    const code = await this.run(['login', '--device', '--server', base, '--timeout', '90'], undefined, line => {
      const found = /enter code ([0-9A-V]{8})\./.exec(line)
      if (found && !approved) approved = this.approve(found[1]).then(() => null, (error: Error) => error)
    })
    const problem = await approved
    if (problem) throw problem
    expect(code, 'the device sign-in exits 0').toBe(0)
  }

  private async approve(userCode: string) {
    const browser = await request.newContext({ baseURL: base, extraHTTPHeaders: { Origin: base } })
    try {
      const options = await (await browser.get('/api/auth-options')).json()
      const session = await browser.post('/api/session', {
        data: { username: this.username, password: this.password },
        headers: { 'X-CSRFToken': options.csrf_token, 'X-Keeplane-Action': '1' },
      })
      expect(session.status(), 'the developer signs in to approve').toBe(200)
      const form = await browser.get('/oauth/confirm-device/?user_code=' + userCode)
      expect(form.status(), 'the device page').toBe(200)
      const first = await browser.post('/oauth/confirm-device/', {
        form: { ...hidden(await form.text()), user_code: userCode }, maxRedirects: 0,
      })
      expect(first.status(), 'the code is accepted').toBe(302)
      const page = await browser.get(first.headers()['location'])
      const text = await page.text()
      expect(text.includes('Allow CLI access?'), 'the page asks to allow CLI access').toBe(true)
      const done = await browser.post('/oauth/confirm-device/', { form: { ...hidden(text), action: 'accept' } })
      expect((await done.text()).includes('CLI access allowed'), 'CLI access is allowed').toBe(true)
    } finally {
      await browser.dispose()
    }
  }

  /** The fixture provider accepts a new key; the developer saves it with `keeplane keys set`. */
  async addKey(model: string) {
    const key = 'own-' + randomBytes(24).toString('hex')
    this.keys.push(key)
    await markKeyAccepted(key, createHash('sha256').update(key).digest('hex'))
    const code = await this.run(['keys', 'set', '--model', model, '--key-stdin'], key + '\n')
    expect(code, 'keeplane keys set exits 0').toBe(0)
  }

  /** True when none of this developer's keys is in the text. */
  keysAbsentFrom(text: string) {
    return this.keys.every(key => !text.includes(key))
  }

  /** Remove the user and the temporary home. Returns what did not go back. */
  async remove(admin: APIRequestContext): Promise<string[]> {
    const failures: string[] = []
    try {
      if (this.id) {
        const removed = await change(admin, 'DELETE', `/api/users/${this.id}`)
        if (removed.status() !== 200) failures.push(`developer removal returned ${removed.status()}`)
      }
    } catch {
      failures.push('a developer could not be removed')
    }
    rmSync(this.home, { recursive: true, force: true })
    return failures
  }
}
