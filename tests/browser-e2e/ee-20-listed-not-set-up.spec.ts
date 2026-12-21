import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { classMode, findModel, setClassMode } from './support/models'
import { StandInRunner } from './support/runner'
import { askModel, finishRouting, levelRow, outsideRow, putOutsideModel, setUpIds, waitListed } from './support/routing'

// EE-20 (E2E-20), Spec 004 ST24: "Listed but unused". A model is put straight
// into the preview's own gateway, outside Keeplane, the way the live model-setup
// test does it (the gateway's management route, from the app's container). The
// admin opens Models and routing and reads that it is added outside Keeplane,
// not set up, and gets no work. The proof that no work reaches it is Keeplane's
// own refusal of an Ask and a runner that was never asked; the guarded port a
// developer's request goes through (and a project with no class) is below the
// screen, in the model-setup live test (MSL-LIVE-01), and not covered here.

test('EE-20: a model already in the gateway is listed as added outside Keeplane, not set up, and gets no work', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee20-${suffix()}-out`
  const upstream = 'up-' + name
  const runner = await StandInRunner.start()
  const mode = await classMode(admin)
  let passed = false
  try {
    // Given: data classes are on, no model is set up in Keeplane, and the
    // gateway has a model Keeplane didn't add.
    await setClassMode(admin, true)
    expect(await setUpIds(admin), 'no model is set up before this test (see the order rule in tests/e2e/user-story-cases.md)').toEqual([])
    runner.serve(upstream, 8192)
    await putOutsideModel(name, upstream)
    await waitListed(admin, name)

    // When: an admin opens Models and routing.
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(page.getByRole('heading', { name: 'Models and routing' })).toBeVisible()

    // Then: the model shows as added outside Keeplane and not set up, getting no work.
    const row = outsideRow(page, name)
    await expect(row).toHaveCount(1)
    await expect(row.getByRole('cell').nth(0)).toContainText('Added outside Keeplane')
    await expect(row.getByRole('cell').nth(1)).toHaveText('Local runner')
    await expect(row.getByRole('cell').nth(3)).toHaveText('Not set')
    await expect(row.getByRole('cell').nth(4)).toHaveText('Not set · gets no work')
    await expect(row.getByRole('button', { name: 'Set up', exact: true })).toBeVisible()
    await expect(row.getByRole('button', { name: 'Edit', exact: true })).toHaveCount(0)
    await expect(page.getByText('A model added outside Keeplane gets no work until you set it up.')).toBeVisible()
    // Routing does not use it: no level has a model and none can be changed, and no persona rule can be added.
    for (const level of ['Simple', 'Standard', 'Complex'] as const) {
      await expect(levelRow(page, level)).toContainText('No model set up yet')
      await expect(levelRow(page, level).getByRole('button', { name: `Change ${level}`, exact: true })).toBeDisabled()
    }
    await expect(page.getByRole('button', { name: 'Add rule', exact: true })).toBeDisabled()

    // And the admin API says the same, and Keeplane refuses work for it: the
    // runner behind the model was never asked a question.
    expect(await findModel(admin, name)).toMatchObject({ approved: false, key_choice: null, approved_classes: [] })
    expect(await askModel(admin, name)).toMatchObject({ status: 403, body: { error: 'This model has not been set up for Keeplane' } })
    expect(runner.completions, 'the runner got no work').toBe(0)
    passed = true
  } finally {
    try {
      await runner.stop()
    } finally {
      await finishRouting(admin, { outside: [name], mode, passed })
    }
  }
})
