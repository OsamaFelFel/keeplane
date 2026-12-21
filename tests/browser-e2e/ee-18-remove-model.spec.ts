import { expect, test, type Page } from '@playwright/test'
import { adminApi, change, readJson, signInAtScreen, suffix } from './support/keeplane'
import { findModel, modelRow, modelsTable } from './support/models'
import { StandInRunner } from './support/runner'
import {
  addRunnerModel, askModel, expectedPicks, finishRouting, gatewayHolds, levelRow, outsideRow, putOutsideModel,
  routing, setUpIds, waitListed,
} from './support/routing'

// EE-18 (E2E-18), Spec 004 ST23: "Remove a model", "Keeplane's own pick" and
// "A model added outside Keeplane". The models are set up through the admin API
// (the outside one is put straight into the preview's own gateway, as an
// operator would, and then set up); the removal is done at Edit model. Each
// test asserts that its model is gone from Keeplane's setup, and for a model
// Keeplane added also from the gateway. A removal makes the model enroller hold
// protected access for about three minutes, so these go late in the order.

const REFUSED = 'This model has not been set up for Keeplane'

/** Open Edit for a model, choose its Remove button and return the confirmation dialog. */
async function openRemove(page: Page, name: string, button: 'Remove model' | 'Remove setup', title: string) {
  await modelRow(page, name).getByRole('button', { name: 'Edit', exact: true }).click()
  const edit = page.getByRole('dialog', { name: `Edit ${name}` })
  await expect(edit).toBeVisible()
  await edit.getByRole('button', { name: button, exact: true }).click()
  const confirm = page.getByRole('dialog', { name: title })
  await expect(confirm).toBeVisible()
  return confirm
}

test('EE-18: an admin removes a model no routing uses, and Keeplane stops sending work to it and removes it from the gateway', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee18-${suffix()}-rm`
  const runner = await StandInRunner.start()
  let passed = false
  try {
    // Given: a model that no persona rule or admin-changed level uses, which gets work.
    expect(await setUpIds(admin), 'no model is set up before this test (see the order rule in tests/e2e/user-story-cases.md)').toEqual([])
    await addRunnerModel(admin, runner, name, 8192)
    const routed = await routing(admin)
    expect(routed.rules).toEqual([])
    expect(routed.levels.some(level => level.changed_by_admin)).toBe(false)
    expect(await gatewayHolds(name), 'the gateway holds the model').toBe(true)
    expect(await askModel(admin, name), 'the model answers before it is removed').toMatchObject({ status: 200, body: { answer: 'OK' } })
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(modelRow(page, name)).toBeVisible()

    // When: the admin chooses Remove model on its Edit dialog and confirms.
    const confirm = await openRemove(page, name, 'Remove model', `Remove ${name}?`)
    await expect(confirm.getByText(`Keeplane stops sending work to ${name} and removes it from the gateway.`)).toBeVisible()
    await confirm.getByRole('button', { name: 'Remove model', exact: true }).click()

    // Then: the row is gone, Keeplane no longer sends work to it, and the gateway no longer holds it.
    await expect(confirm).toBeHidden({ timeout: 90_000 })
    await expect(page.getByRole('status')).toContainText(`Removed ${name} from Keeplane and the gateway.`)
    await expect(modelsTable(page).getByRole('cell', { name, exact: true })).toHaveCount(0)
    expect(await findModel(admin, name)).toBeUndefined()
    expect(await gatewayHolds(name), 'the gateway still holds the model').toBe(false)
    const before = runner.completions
    expect(await askModel(admin, name), 'asking the removed model').toMatchObject({ status: 403, body: { error: REFUSED } })
    expect(runner.completions, 'the runner got no work').toBe(before)
    passed = true
  } finally {
    try {
      await runner.stop()
    } finally {
      await finishRouting(admin, { models: [name], passed })
    }
  }
})

test("EE-18: removing the model a level's own pick uses makes Keeplane pick another model for that level", async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const big = `ee18-${tag}-big`
  const small = `ee18-${tag}-small`
  const picks = expectedPicks({ [big]: 32768, [small]: 8192 })
  const runner = await StandInRunner.start()
  let passed = false
  try {
    // Given: two models; Complex is on Keeplane's own pick and uses the larger window.
    expect(await setUpIds(admin), 'no model is set up before this test (see the order rule in tests/e2e/user-story-cases.md)').toEqual([])
    await addRunnerModel(admin, runner, small, 8192)
    await addRunnerModel(admin, runner, big, 32768)
    expect(picks.Complex).toBe(big)
    const start = await routing(admin)
    expect(start.rules).toEqual([])
    expect(start.levels.some(level => level.changed_by_admin)).toBe(false)
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(levelRow(page, 'Complex')).toHaveText(new RegExp(`^Complex\\s*${big}\\s*·\\s*Keeplane's pick`))
    await expect(levelRow(page, 'Simple')).toHaveText(new RegExp(`^Simple\\s*${small}\\s*·\\s*Keeplane's pick`))

    // When: the admin removes the model Complex uses.
    const confirm = await openRemove(page, big, 'Remove model', `Remove ${big}?`)
    await confirm.getByRole('button', { name: 'Remove model', exact: true }).click()

    // Then: Keeplane picks the other model for that level, and no level is marked as changed by an admin.
    await expect(confirm).toBeHidden({ timeout: 90_000 })
    await expect(page.getByRole('status')).toContainText(`Removed ${big} from Keeplane and the gateway.`)
    for (const level of ['Simple', 'Standard', 'Complex'] as const) {
      await expect(levelRow(page, level)).toHaveText(new RegExp(`^${level}\\s*${small}\\s*·\\s*Keeplane's pick`))
    }
    const levels = (await routing(admin)).levels
    expect(levels.map(level => level.model_id)).toEqual([small, small, small])
    expect(levels.some(level => level.changed_by_admin)).toBe(false)
    passed = true
  } finally {
    try {
      await runner.stop()
    } finally {
      await finishRouting(admin, { models: [big, small], passed })
    }
  }
})

test('EE-18: removing the setup of a model added outside Keeplane keeps it in the gateway and lists it again as not set up, getting no work', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee18-${suffix()}-out`
  const upstream = 'up-' + name
  const runner = await StandInRunner.start()
  let passed = false
  try {
    // Given: a model put into the gateway outside Keeplane, which an admin set up.
    expect(await setUpIds(admin), 'no model is set up before this test (see the order rule in tests/e2e/user-story-cases.md)').toEqual([])
    const routed = await routing(admin)
    expect(routed.rules).toEqual([])
    expect(routed.levels.some(level => level.changed_by_admin)).toBe(false)
    runner.serve(upstream, 8192)
    await putOutsideModel(name, upstream)
    await waitListed(admin, name)
    const setUp = await change(admin, 'POST', `/api/models/${name}/setup`, { key_choice: 'none', approved_classes: [] })
    expect(setUp.status(), 'setting the outside model up through the API').toBe(200)
    const listed = (await readJson(admin, '/api/models')).models.find((model: { id: string }) => model.id === name)
    expect(listed).toMatchObject({ approved: true, owned_by_keeplane: false })
    expect(await askModel(admin, name), 'the set-up model answers').toMatchObject({ status: 200, body: { answer: 'OK' } })
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(modelRow(page, name)).toBeVisible()

    // When: the admin chooses Remove setup on its Edit dialog and confirms.
    const confirm = await openRemove(page, name, 'Remove setup', 'Remove Keeplane setup?')
    await expect(confirm.getByText(`Keeplane stops sending work to ${name}. The model stays in the gateway.`)).toBeVisible()
    await confirm.getByRole('button', { name: 'Remove setup', exact: true }).click()

    // Then: it stays in the gateway and Models shows it again as added outside Keeplane, getting no work.
    await expect(confirm).toBeHidden({ timeout: 90_000 })
    await expect(page.getByRole('status')).toContainText(`Removed Keeplane setup for ${name}. The gateway model remains.`)
    const row = outsideRow(page, name)
    await expect(row).toContainText('Added outside Keeplane')
    await expect(row.getByRole('cell').nth(3)).toHaveText('Not set')
    await expect(row.getByRole('button', { name: 'Set up', exact: true })).toBeVisible()
    expect(await gatewayHolds(name), 'the gateway still holds the model').toBe(true)
    expect(await findModel(admin, name)).toMatchObject({ approved: false })
    const before = runner.completions
    expect(await askModel(admin, name), 'asking the model after its setup was removed').toMatchObject({ status: 403, body: { error: REFUSED } })
    expect(runner.completions, 'the runner got no work').toBe(before)
    passed = true
  } finally {
    try {
      await runner.stop()
    } finally {
      await finishRouting(admin, { outside: [name], passed })
    }
  }
})
