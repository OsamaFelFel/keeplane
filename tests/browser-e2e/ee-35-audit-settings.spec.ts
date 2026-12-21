import { expect, test } from '@playwright/test'
import { adminApi, change, readJson, signInAtScreen, suffix } from './support/keeplane'
import { StandInRunner } from './support/runner'
import {
  auditRecords, classMode, expectAuditOptionsOff, openAudit, removeClassNamed, removeModelSetup,
  restoreOffState, runnerAddress, setAuditOption, setClassMode,
} from './support/classes-audit'

// EE-35 (E2E-35), Spec 006 ST21: "Settings changes". Settings changes are
// recorded (the Given) and data classes are on. At the screens the admin adds a
// model (Models and routing), changes the Simple complexity pick (Models and
// routing) and adds a data class (Data classes). At the Audit screen, Show
// Settings changes and a search for this test's tag lists one record for each:
// who changed what, and when. The model's complexity pick, the model and the
// class are put back and the switches are checked to be off.

test('EE-35: Audit shows who changed a model, a complexity pick and a data class, and when', async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const model = `ee35-${tag}-m`
  const className = `Ee35 ${tag}`
  const originalMode = await classMode(admin)
  const runner = await StandInRunner.start()
  const started = Date.now()
  let modelAdded = false
  try {
    await expectAuditOptionsOff(admin)
    expect(originalMode, 'data classes are off before this test (see the order rule in tests/e2e/user-story-cases.md)').toBe(false)
    const before = await readJson(admin, '/api/models')
    expect((before.levels as { level: string; name: string; changed_by_admin: boolean }[]).some(level => level.changed_by_admin),
      'no complexity pick was changed by an admin before this test').toBe(false)
    await setClassMode(admin, true)
    await setAuditOption(admin, 'settings', true)
    runner.serve(model, 8192)
    await signInAtScreen(page)

    // When 1: Models and routing, Add model from the stand-in runner.
    await page.goto('/app/models')
    await page.getByRole('button', { name: 'Add model' }).click()
    const adding = page.getByRole('dialog', { name: 'Add model' })
    await adding.getByLabel('Runner address').fill(runnerAddress)
    await adding.getByRole('button', { name: 'Find models' }).click()
    await adding.getByLabel('Model', { exact: true }).selectOption(model)
    await adding.getByRole('button', { name: 'Add model', exact: true }).click()
    await expect(page.getByRole('status')).toHaveText(`Added ${model}.`)
    modelAdded = true
    await expect(page.getByRole('cell', { name: model, exact: true })).toBeVisible()

    // When 2: change Simple to that model.
    await page.getByRole('button', { name: 'Change Simple' }).click()
    const picking = page.getByRole('dialog', { name: 'Model for Simple' })
    await picking.getByLabel('Model', { exact: true }).selectOption(model)
    await picking.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(page.getByRole('status')).toHaveText(`Simple now uses ${model}.`)

    // When 3: Data classes, Add class.
    await page.goto('/app/data-classes')
    await page.getByRole('button', { name: 'Add class' }).click()
    const classDialog = page.getByRole('dialog', { name: 'Add class' })
    await classDialog.getByLabel('Name', { exact: true }).fill(className)
    await classDialog.getByRole('button', { name: 'Add class', exact: true }).click()
    await expect(page.getByRole('status')).toHaveText(`Added ${className}.`)

    // Then: Audit lists one settings record for each, with who and when.
    await openAudit(page, 'Settings changes', tag)
    const rows = page.getByRole('region', { name: 'Audit records table' }).locator('tbody').getByRole('row')
    await expect(page.getByText('Showing 1–3 of 3 records')).toBeVisible()
    await expect(rows).toHaveCount(3)
    const text = (what: RegExp) => rows.filter({ hasText: what })
    await expect(text(new RegExp(`Set up model ${model}\\b`))).toHaveCount(1)
    await expect(text(new RegExp(`Changed complexity pick Simple: Keeplane's pick to model ${model}`))).toHaveCount(1)
    await expect(text(new RegExp(`Added data class ${className}\\b`))).toHaveCount(1)
    for (const record of await rows.filter({ hasText: tag }).all()) {
      await expect(record.getByRole('cell').nth(1)).toHaveText('first-admin')
      expect((await record.getByRole('cell').nth(0).textContent())?.trim(), 'a time is shown').toMatch(/\d/)
    }
    // The stored times are UTC and fall inside this test's run.
    const stored = await auditRecords(admin, 'settings', tag)
    expect(stored.total).toBe(3)
    for (const record of stored.records) {
      expect(record.who).toBe('first-admin')
      expect(record.when).toMatch(/\+00:00$/)
      const at = Date.parse(record.when)
      expect(at).toBeGreaterThanOrEqual(started - 2_000)
      expect(at).toBeLessThanOrEqual(Date.now() + 2_000)
    }
  } finally {
    const failures: string[] = []
    // Put the Simple pick back to Keeplane's, then remove the class and the model.
    const listing = await readJson(admin, '/api/models')
    for (const level of (listing.levels as { level: string; changed_by_admin: boolean }[]).filter(item => item.changed_by_admin)) {
      const reset = await change(admin, 'POST', `/api/levels/${level.level}`, { model_id: null })
      if (reset.status() !== 200) failures.push(`level ${level.level} reset returned ${reset.status()}`)
    }
    await removeClassNamed(admin, className, failures)
    if (modelAdded) await removeModelSetup(admin, model, failures)
    await runner.stop()
    await restoreOffState(admin, failures, originalMode)
    const after = await readJson(admin, '/api/models')
    if ((after.levels as { changed_by_admin: boolean }[]).some(level => level.changed_by_admin)) failures.push('a level is still changed by an admin')
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
