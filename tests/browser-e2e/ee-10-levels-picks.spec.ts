import { expect, test, type Page } from '@playwright/test'
import { adminApi, change, readJson, signInAtScreen, suffix } from './support/keeplane'
import { StandInRunner } from './support/runner'

// EE-10 (E2E-10), Spec 004 ST13: "Keeplane's picks", "How Keeplane picks",
// "Context window not known". The models are set up through the admin API, each
// from a stand-in runner that reports its context window. The expected picks
// are worked out here from those windows, as the scenarios say, and read at the
// Models and routing screen. Nothing on the screen is answered by the test.

const address = 'http://host.docker.internal:14424'
const KNOWN: Record<string, number> = { a: 32768, b: 8192, c: 8192, d: 4096 }
const UNKNOWN = 'z'

type Level = 'Simple' | 'Standard' | 'Complex'

async function levelRow(page: Page, level: Level) {
  return page.getByRole('region', { name: 'Complexity levels table' })
    .getByRole('row').filter({ has: page.getByRole('cell', { name: level, exact: true }) })
}

async function expectPicks(page: Page, picks: Record<Level, string>) {
  await page.goto('/app/models')
  await expect(page.getByRole('heading', { name: 'Models and routing' })).toBeVisible()
  for (const level of ['Simple', 'Standard', 'Complex'] as Level[]) {
    const row = await levelRow(page, level)
    await expect(row).toHaveText(new RegExp(`^${level}\\s*${picks[level]}\\s*·\\s*Keeplane's pick`))
  }
}

test("EE-10: Models and routing shows Keeplane's pick for Simple, Standard and Complex", async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const id = (letter: string) => `ee10-${tag}-${letter}`
  const added: string[] = []
  const runner = await StandInRunner.start()
  try {
    // Given: no model is set up and no level was changed by an admin. Set-up
    // models of another test would change the picks, so this fails loudly.
    const before = await readJson(admin, '/api/models')
    expect((before.models as { id: string; approved: boolean }[]).filter(model => model.approved).map(model => model.id),
      'no model is set up before this test (see the order rule in tests/e2e/user-story-cases.md)').toEqual([])
    expect((before.levels as { changed_by_admin: boolean }[]).some(level => level.changed_by_admin)).toBe(false)

    async function setUp(letter: string, window: number | null) {
      runner.serve('up-' + id(letter), window)
      const response = await change(admin, 'POST', '/api/models', {
        name: id(letter), model: 'up-' + id(letter), source: 'runner', address, approved_classes: [],
      })
      expect(response.status(), `adding ${id(letter)}: ${await response.text()}`).toBe(200)
      added.push(id(letter))
    }

    // Known windows. Names run against the windows (a is largest, d smallest)
    // and b and c share a window, so only the model ID tells them apart.
    // Added c before b, so the tie between them is told by model ID, not by order added.
    for (const letter of ['d', 'a', 'c', 'b']) await setUp(letter, KNOWN[letter])
    await signInAtScreen(page)
    await page.goto('/app/models')
    for (const letter of Object.keys(KNOWN)) await expect(page.getByRole('cell', { name: id(letter), exact: true })).toBeVisible()
    // Smallest window first, then model ID: d, b, c, a. Simple is the first,
    // Complex the last, Standard the one in the middle.
    await expectPicks(page, { Simple: id('d'), Standard: id('b'), Complex: id('a') })

    // A model whose window Keeplane isn't told ranks below every known one,
    // although its name sorts last: d, b, c, a become z, d, b, c, a.
    await setUp(UNKNOWN, null)
    await expectPicks(page, { Simple: id(UNKNOWN), Standard: id('b'), Complex: id('a') })
  } finally {
    const failures: string[] = []
    for (const name of added) {
      const removed = await change(admin, 'DELETE', `/api/models/${name}/setup`)
      if (removed.status() !== 200) failures.push(`${name} removal returned ${removed.status()}`)
    }
    await runner.stop()
    if (added.length) {
      const after = await readJson(admin, '/api/models')
      const left = (after.models as { id: string }[]).filter(model => added.includes(model.id)).map(model => model.id)
      if (left.length) failures.push('still listed: ' + left.join(', '))
      const picked = (after.levels as { model_id: string | null }[]).filter(level => level.model_id)
      if (picked.length) failures.push('a level still has a model')
    }
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
