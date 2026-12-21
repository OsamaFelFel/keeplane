import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { StandInRunner } from './support/runner'
import { addRunnerModel, expectedPicks, finishRouting, levelRow, routing, setUpIds } from './support/routing'

// EE-11 (E2E-11), Spec 004 ST13: "Change a pick" and "Go back to Keeplane's
// pick". Three models are set up through the admin API from a stand-in runner
// that reports their context windows, so Keeplane's pick for each level is known
// (worked out here from the windows). At Models and routing the admin changes
// the Standard level to another model, then chooses Use Keeplane's pick.

const WINDOWS: Record<string, number> = { a: 32768, b: 8192, d: 4096 }

test("EE-11: an admin changes a level's model, marked as changed by an admin, and goes back to Keeplane's pick", async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const id = (letter: string) => `ee11-${tag}-${letter}`
  const names = Object.keys(WINDOWS).map(id)
  const picks = expectedPicks(Object.fromEntries(Object.entries(WINDOWS).map(([letter, window]) => [id(letter), window])))
  const runner = await StandInRunner.start()
  let passed = false
  try {
    // Given: only these three models are set up and no level was changed by an
    // admin (set-up models of another test would change the picks, so this fails
    // loudly), and the levels show Keeplane's picks: Simple d, Standard b, Complex a.
    expect(await setUpIds(admin), 'no model is set up before this test (see the order rule in tests/e2e/user-story-cases.md)').toEqual([])
    for (const letter of ['d', 'a', 'b']) await addRunnerModel(admin, runner, id(letter), WINDOWS[letter])
    expect(picks).toEqual({ Simple: id('d'), Standard: id('b'), Complex: id('a') })
    expect((await routing(admin)).levels.some(level => level.changed_by_admin)).toBe(false)
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(page.getByRole('heading', { name: 'Models and routing' })).toBeVisible()
    for (const level of ['Simple', 'Standard', 'Complex'] as const) {
      await expect(levelRow(page, level)).toHaveText(new RegExp(`^${level}\\s*${picks[level]}\\s*·\\s*Keeplane's pick`))
    }

    // When: the admin opens Change on Standard, chooses another model and saves.
    await levelRow(page, 'Standard').getByRole('button', { name: 'Change Standard', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: 'Model for Standard' })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByLabel('Model', { exact: true })).toHaveValue(id('b'))
    await expect(dialog.getByText(`Keeplane's pick is ${id('b')}.`)).toBeVisible()
    // Use Keeplane's pick is offered only for a level an admin changed.
    await expect(dialog.getByRole('button', { name: "Use Keeplane's pick", exact: true })).toBeDisabled()
    await dialog.getByLabel('Model', { exact: true }).selectOption(id('a'))
    await dialog.getByRole('button', { name: 'Save', exact: true }).click()

    // Then: the level shows that model, marked as changed by an admin; the other
    // levels are still Keeplane's picks, and it holds after a reload.
    await expect(dialog).toBeHidden({ timeout: 30_000 })
    await expect(page.getByRole('status')).toContainText(`Standard now uses ${id('a')}.`)
    const changed = new RegExp(`^Standard\\s*${id('a')}\\s*·\\s*changed by an admin`)
    await expect(levelRow(page, 'Standard')).toHaveText(changed)
    await expect(levelRow(page, 'Simple')).toHaveText(new RegExp(`^Simple\\s*${id('d')}\\s*·\\s*Keeplane's pick`))
    await expect(levelRow(page, 'Complex')).toHaveText(new RegExp(`^Complex\\s*${id('a')}\\s*·\\s*Keeplane's pick`))
    await page.goto('/app/models')
    await expect(levelRow(page, 'Standard')).toHaveText(changed)
    const levels = (await routing(admin)).levels
    expect(levels.find(level => level.level === 'standard')).toMatchObject({ model_id: id('a'), changed_by_admin: true, admin_model_id: id('a'), keeplane_pick: id('b') })
    expect(levels.filter(level => level.changed_by_admin).map(level => level.level)).toEqual(['standard'])

    // When: the admin opens Change on Standard again and chooses Use Keeplane's pick.
    await levelRow(page, 'Standard').getByRole('button', { name: 'Change Standard', exact: true }).click()
    const again = page.getByRole('dialog', { name: 'Model for Standard' })
    await expect(again).toBeVisible()
    await again.getByRole('button', { name: "Use Keeplane's pick", exact: true }).click()

    // Then: the level shows Keeplane's pick again.
    await expect(again).toBeHidden({ timeout: 30_000 })
    await expect(page.getByRole('status')).toContainText("Standard uses Keeplane's pick again.")
    await expect(levelRow(page, 'Standard')).toHaveText(new RegExp(`^Standard\\s*${id('b')}\\s*·\\s*Keeplane's pick`))
    const back = (await routing(admin)).levels
    expect(back.find(level => level.level === 'standard')).toMatchObject({ model_id: id('b'), changed_by_admin: false, admin_model_id: null })
    expect(back.filter(level => level.changed_by_admin), 'no level is changed by an admin').toEqual([])
    expect(back.map(level => level.model_id)).toEqual([id('d'), id('b'), id('a')])
    passed = true
  } finally {
    try {
      await runner.stop()
    } finally {
      await finishRouting(admin, { models: names, passed })
    }
  }
})
