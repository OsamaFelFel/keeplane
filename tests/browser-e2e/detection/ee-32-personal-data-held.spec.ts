import { expect, test, type Page } from '@playwright/test'
import { signInAtScreen } from '../support/keeplane'
import { CLEAN, PERSONAL, breakDetector, closeWorld, detectionSetting, fixDetector, fixture, heldMessage, openWorld, restoreAppIfChanged, setDetection, setHeldRequestsRecorded, untilAnswered, type World } from './world'

// EE-32 (E2E-32), Spec 005 ST20: "Detection fails" (and its Audit side). The
// holds for requests with personal data, started at the command, are in
// tests/e2e/test_user_story_detection_command.py. This spec is the part that
// needs the admin's screen: with detection on and handling requests as
// Confidential, a request over 100 000 characters (the product's "too long"
// case, which detection does not check) and any request while the detector
// cannot load its model are handled as Confidential, and Audit records each
// with its reason. These requests are sent by raw HTTP to the guarded gateway
// with a developer's session token, not by `keeplane code`: the order of the
// job runs the command tests before this spec, and the fault needs the screen.
// The detector runs inside the app here, so the fault is the app started again
// with a model name that is not installed, then started again as the job started it.

const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** The Held-back requests records of this test's project, at the Audit screen. */
async function auditRows(page: Page, world: World) {
  await page.goto('/app/audit')
  await expect(page.getByRole('heading', { name: 'Audit', exact: true })).toBeVisible()
  await page.getByLabel('Show', { exact: true }).selectOption({ label: 'Held-back requests' })
  await page.getByLabel('Search records').fill(world.tag)
  return page.getByRole('region', { name: 'Audit records table' }).getByRole('row').filter({ hasText: 'Request HR-' })
}

function pattern(world: World, reason: string, ending: string) {
  return new RegExp(`Request HR-[0-9a-f]{12} in ${escaped(world.project.name)} held back because detection couldn't check it, `
    + `handled as Confidential \\(${escaped(reason)}\\); ${ending}`)
}

test.afterAll(async () => { await restoreAppIfChanged() })

test('EE-32: a request with personal data, or one detection cannot check, is handled as Confidential and recorded', async ({ page }) => {
  test.setTimeout(1_800_000)
  const world = await openWorld('e32', [{ key: 'public', classes: ['Public'] }, { key: 'conf', classes: ['Confidential'] }])
  const open = world.names.public
  const conf = world.names.conf
  const code = fixture(CLEAN.code)
  const stack = fixture(CLEAN.stack)
  const long = (code.text + '\n\n').repeat(1200)
  expect(long.length, 'the long request is over the detector limit and under the gateway limit').toBeGreaterThan(100_000)
  expect(long.length).toBeLessThan(1024 * 1024)
  let passed = false
  let broken = false
  try {
    // Given: recording held-back requests is on, detection is on and handles requests as Confidential.
    await setHeldRequestsRecorded(world.admin, true)
    await setDetection(world.admin, true, 'confidential')
    expect(await detectionSetting(world.admin)).toEqual({ enabled: true, class_id: 'confidential', available: true })
    await signInAtScreen(page)

    // When a request carries an email, a phone number or a card number (the fixed English set), it is
    // handled as Confidential: refused for the Public-only model, answered only by the Confidential-only one.
    // A request with code and no personal data, in the same state, is answered by the Public-only model.
    for (const id of [PERSONAL.email, PERSONAL.phone, PERSONAL.card]) {
      const personal = fixture(id)
      const start = world.counts()
      const refused = await world.send('public', personal.text)
      expect([id, refused.status, refused.error]).toEqual([id, 403, heldMessage('Confidential', open)])
      expect([id, (await world.send('conf', personal.text)).status]).toEqual([id, 200])
      const end = world.counts()
      expect([id, end.public - start.public, end.conf - start.conf]).toEqual([id, 0, 1])
    }
    const cleanStart = world.counts()
    expect((await world.send('public', code.text)).status).toBe(200)
    expect(world.counts().public - cleanStart.public).toBe(1)
    // And Audit records why each was held: "Personal data detected".
    let rows = await auditRows(page, world)
    const detected = (ending: string) => new RegExp(`Request HR-[0-9a-f]{12} in ${escaped(world.project.name)} held back by detection, `
      + `handled as Confidential \\(Personal data detected\\); ${ending}`)
    await expect(rows.filter({ hasText: detected(`model ${escaped(open)} isn't approved for it, nothing was sent$`) })).toHaveCount(3)
    await expect(rows.filter({ hasText: detected(`approved model ${escaped(conf)}$`) })).toHaveCount(3)

    // When the request is longer than detection can check, it is handled as Confidential.
    let before = world.counts()
    const longRefused = await world.send('public', long)
    expect(longRefused.status).toBe(403)
    expect(longRefused.error).toBe(heldMessage('Confidential', open))
    expect((await world.send('conf', long)).status).toBe(200)
    let after = world.counts()
    expect([after.public - before.public, after.conf - before.conf]).toEqual([0, 1])
    // And Audit records why: "Detection took longer than 200 ms" (the product's words for a request too long to check).
    rows = await auditRows(page, world)
    await expect(rows.filter({ hasText: pattern(world, 'Detection took longer than 200 ms', `model ${escaped(open)} isn't approved for it, nothing was sent$`) })).toHaveCount(1)
    await expect(rows.filter({ hasText: pattern(world, 'Detection took longer than 200 ms', `approved model ${escaped(conf)}$`) })).toHaveCount(1)

    // When the detector cannot load its model, a request with no personal data is handled as Confidential.
    broken = true
    const stale = world.admin
    world.admin = await breakDetector()
    await stale.dispose()
    expect(await detectionSetting(world.admin)).toEqual({ enabled: true, class_id: 'confidential', available: false })
    // The browser is still signed in (sessions are kept by the app); sign in again only if it asks.
    await page.goto('/app/data-classes')
    const detectSwitch = page.getByRole('switch', { name: 'Detect personal data in requests' })
    await expect(detectSwitch.or(page.getByLabel('Username'))).toBeVisible()
    if (await page.getByLabel('Username').isVisible()) {
      await signInAtScreen(page)
      await page.goto('/app/data-classes')
    }
    await expect(detectSwitch).toBeChecked()
    await expect(page.getByText("Personal-data detection isn't installed. Install it, then turn this on.")).toBeVisible()
    before = world.counts()
    const downRefused = await world.send('public', stack.text)
    expect(downRefused.status).toBe(403)
    expect(downRefused.error).toBe(heldMessage('Confidential', open))
    expect((await world.send('conf', stack.text)).status).toBe(200)
    after = world.counts()
    expect([after.public - before.public, after.conf - before.conf]).toEqual([0, 1])
    // And Audit records why: "Detection was down".
    rows = await auditRows(page, world)
    await expect(rows.filter({ hasText: pattern(world, 'Detection was down', `model ${escaped(open)} isn't approved for it, nothing was sent$`) })).toHaveCount(1)
    expect(await rows.filter({ hasText: pattern(world, 'Detection was down', `approved model ${escaped(conf)}$`) }).count()).toBeGreaterThanOrEqual(1)

    // Put the detector back, and check that it checks again: the same clean
    // request is answered by the model approved for Public, a request with
    // personal data is held again.
    const down = world.admin
    world.admin = await fixDetector()
    await down.dispose()
    broken = false
    expect(await detectionSetting(world.admin)).toEqual({ enabled: true, class_id: 'confidential', available: true })
    await untilAnswered(world, 'public', 240)
    before = world.counts()
    expect((await world.send('public', stack.text)).status, 'a request with no personal data once the detector is back').toBe(200)
    const backHeld = await world.send('public', fixture('EN2-027').text)
    expect(backHeld.status).toBe(403)
    expect(backHeld.error).toBe(heldMessage('Confidential', open))
    after = world.counts()
    expect([after.public - before.public, after.conf - before.conf]).toEqual([1, 0])
    passed = true
  } finally {
    if (broken) {
      try { world.admin = await fixDetector() } catch { world.failures.push('the app was not started again with its detector') }
    }
    await closeWorld(world, passed)
  }
})
