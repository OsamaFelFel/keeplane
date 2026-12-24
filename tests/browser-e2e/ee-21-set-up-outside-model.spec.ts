import { expect, test } from '@playwright/test'
import { adminApi, answersOrIsNotReady, signInAtScreen, suffix } from './support/keeplane'
import { classMode, findModel, modelRow, modelsTable, setClassMode } from './support/models'
import { StandInRunner } from './support/runner'
import { askModel, finishRouting, levelRow, outsideRow, putOutsideModel, setUpIds, waitListed } from './support/routing'

// EE-21 (E2E-21), Spec 004 ST24: "Set it up" and "Set it up with data classes
// off". A model is put straight into the preview's own gateway, outside Keeplane
// (the route the model-setup live test uses), and the admin sets it up at Set up.
// The stand-in runner on the allowed address answers Keeplane's check and the
// question asked afterwards. A runner model offers one key choice, No key
// needed, so the admin's choice of key is not varied here (the other two are
// shown and disabled). "Work can go to it like any other model" is shown by
// Keeplane's own Ask reaching the runner and by the levels using the model; the
// guarded port a developer's request goes through is below the screen
// (MSL-LIVE-02) and not covered here.

const REFUSED = 'This model has not been set up for Keeplane'

for (const on of [true, false]) {
  test(`EE-21: with data classes ${on ? 'on' : 'off'}, an admin sets up a model added outside Keeplane and work can go to it`, async ({ page }) => {
    const admin = await adminApi()
    const name = `ee21-${suffix()}-${on ? 'on' : 'off'}`
    const upstream = 'up-' + name
    const runner = await StandInRunner.start()
    const mode = await classMode(admin)
    let passed = false
    try {
      // Given: data classes are on or off as this case says, nothing else is set up, and the
      // gateway has a model Keeplane didn't add, which gets no work.
      await setClassMode(admin, on)
      expect(await setUpIds(admin), 'no model is set up before this test (see the order rule in tests/e2e/user-story-cases.md)').toEqual([])
      runner.serve(upstream, 8192)
      await putOutsideModel(name, upstream)
      await waitListed(admin, name)
      expect(await askModel(admin, name)).toMatchObject({ status: 403, body: { error: REFUSED } })
      expect(runner.completions).toBe(0)
      await signInAtScreen(page)
      await page.goto('/app/models')
      await expect(outsideRow(page, name).getByRole('cell').nth(3)).toHaveText('Not set')

      // When: the admin chooses Set up, sets its key choice (and approved classes), and saves.
      await outsideRow(page, name).getByRole('button', { name: 'Set up', exact: true }).click()
      const dialog = page.getByRole('dialog', { name: `Set up ${name}` })
      await expect(dialog).toBeVisible()
      await expect(dialog.getByText('Local runner · Local. Keeplane checks that the model answers before saving.')).toBeVisible()
      await expect(dialog.getByRole('radio', { name: 'No key needed', exact: true })).toBeChecked()
      await expect(dialog.getByRole('radio', { name: 'One shared key for the organization', exact: true })).toBeDisabled()
      await expect(dialog.getByRole('radio', { name: 'Each developer adds their own key', exact: true })).toBeDisabled()
      if (on) {
        await dialog.getByRole('checkbox', { name: 'Public', exact: true }).check()
      } else {
        await expect(dialog.getByText('Approved for')).toHaveCount(0)
        await expect(dialog.getByRole('checkbox')).toHaveCount(0)
      }
      await dialog.getByRole('button', { name: 'Save', exact: true }).click()

      // Then: it is set up like any other model.
      await expect(dialog).toBeHidden({ timeout: 90_000 })
      await expect(page.getByRole('status')).toContainText(`Set up ${name}.`)
      const row = modelRow(page, name)
      await expect(row).toBeVisible()
      await expect(row.getByRole('cell').nth(3)).toHaveText('None')
      await expect(row.getByRole('button', { name: 'Edit', exact: true })).toBeVisible()
      await expect(row.getByText('Added outside Keeplane')).toHaveCount(0)
      if (on) await expect(row.getByRole('cell').nth(4)).toHaveText('Public')
      else await expect(modelsTable(page).getByRole('columnheader', { name: 'Approved for' })).toHaveCount(0)
      await expect(levelRow(page, 'Complex')).toHaveText(new RegExp(`^Complex\\s*${name}\\s*·\\s*Keeplane's pick`))
      expect(await findModel(admin, name)).toMatchObject({ approved: true, key_choice: 'none', approved_classes: on ? ['Public'] : [] })

      // And work goes to it: Keeplane's own Ask reaches the runner behind it, once.
      if (on) {
        await answersOrIsNotReady(admin, name, 'OK', () => runner.completions)
      } else {
        const asked = runner.completions
        expect(await askModel(admin, name)).toMatchObject({ status: 200, body: { answer: 'OK' } })
        expect(runner.completions, 'the runner answered one question').toBe(asked + 1)

        // The preview's one copy shows everything, on the Gateway copies section.
        await page.reload()
        const copies = page.getByRole('region', { name: 'Gateway copies' })
        await expect(async () => {
          await copies.getByRole('button', { name: 'Check again' }).click()
          await expect(copies.getByRole('listitem')).toContainText('The gateway: Up to date', { timeout: 5_000 })
        }).toPass({ timeout: 60_000 })
      }
      passed = true
    } finally {
      try {
        await runner.stop()
      } finally {
        await finishRouting(admin, { outside: [name], mode, passed })
      }
    }
  })
}
