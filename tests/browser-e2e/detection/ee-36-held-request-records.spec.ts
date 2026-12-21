import { expect, test } from '@playwright/test'
import { readJson, signInAtScreen } from '../support/keeplane'
import { PERSONAL, closeWorld, detectionSetting, fixture, heldMessage, openWorld, setDetection, setHeldRequestsRecorded } from './world'

// EE-36 (E2E-36), Spec 006 ST21: "Held-back requests". Recording held-back
// requests is on and detection is on, handling requests as Confidential. A
// developer's request with an email goes to a model approved only for Public
// (refused) and to one approved for Confidential (answered). At Audit the admin
// shows Held-back requests and searches for the project: each held-back request
// has a record with a reference, who sent it, when, its project, the class it
// was handled as and why, and neither the page nor the record holds the prompt.

const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

test('EE-36: Audit shows a record of each held-back request without its prompt', async ({ page }) => {
  test.setTimeout(1_200_000)
  const world = await openWorld('e36', [{ key: 'public', classes: ['Public'] }, { key: 'conf', classes: ['Confidential'] }])
  const { public: open, conf } = world.names
  const personal = fixture(PERSONAL.email)
  const project = world.project.name
  let passed = false
  try {
    // Given: held-back requests are recorded, and detection is on and handles requests as Confidential.
    await setHeldRequestsRecorded(world.admin, true)
    await setDetection(world.admin, true, 'confidential')
    expect(await detectionSetting(world.admin)).toEqual({ enabled: true, class_id: 'confidential', available: true })

    // When detection holds back a request (to a model not approved for the class) and one is let through to an approved model.
    const sentAt = Date.now()
    const refused = await world.send('public', personal.text)
    expect(refused.status).toBe(403)
    expect(refused.error).toBe(heldMessage('Confidential', open))
    const allowed = await world.send('conf', personal.text)
    expect(allowed.status).toBe(200)
    const doneAt = Date.now()

    // Then at Audit, Held-back requests for this project lists one record for each.
    await signInAtScreen(page)
    await page.goto('/app/audit')
    await expect(page.getByRole('heading', { name: 'Audit', exact: true })).toBeVisible()
    await expect(page.getByRole('switch', { name: 'Requests held back by personal-data detection' })).toBeChecked()
    await page.getByLabel('Show', { exact: true }).selectOption({ label: 'Held-back requests' })
    await page.getByLabel('Search records').fill(world.tag)
    const table = page.getByRole('region', { name: 'Audit records table' })
    const rows = table.getByRole('row').filter({ hasText: 'Request HR-' })
    await expect(rows).toHaveCount(2)
    const start = `Request HR-[0-9a-f]{12} in ${escaped(project)} held back by detection, handled as Confidential \\(Personal data detected\\); `
    const refusedRow = rows.filter({ hasText: new RegExp(start + `model ${escaped(open)} isn't approved for it, nothing was sent$`) })
    const allowedRow = rows.filter({ hasText: new RegExp(start + `approved model ${escaped(conf)}$`) })
    await expect(refusedRow).toHaveCount(1)
    await expect(allowedRow).toHaveCount(1)
    for (const row of [refusedRow, allowedRow]) {
      const cells = row.getByRole('cell')
      await expect(cells.nth(1)).toHaveText(world.developer!.username)
      expect((await cells.nth(0).innerText()).trim().length, 'the record shows when').toBeGreaterThan(0)
    }

    // The records' own times are those of the two requests, each has its own reference, and none holds the prompt.
    const listing = await readJson(world.admin, '/api/audit/records?' + new URLSearchParams({ kind: 'held_requests', search: world.tag, page: '1' }))
    const records = listing.records as { when: string; who: string; what: string }[]
    expect(records).toHaveLength(2)
    for (const record of records) {
      expect(record.who).toBe(world.developer!.username)
      const at = Date.parse(record.when)
      expect(at).toBeGreaterThan(sentAt - 120_000)
      expect(at).toBeLessThan(doneAt + 120_000)
    }
    const references = records.map(record => /Request (HR-[0-9a-f]{12})/.exec(record.what)?.[1])
    expect(new Set(references).size).toBe(2)
    const secrets = [personal.text, ...personal.expect.map(item => item.value), 'hard-coded', 'SUPPORT_CONTACT']
    const shown = await page.locator('body').innerText()
    for (const secret of secrets) {
      expect(shown.includes(secret), 'the prompt is not on the screen').toBe(false)
      expect(records.some(record => record.what.includes(secret)), 'the prompt is not in a record').toBe(false)
    }
    passed = true
  } finally {
    await closeWorld(world, passed)
  }
})
