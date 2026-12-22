import { expect, test } from '@playwright/test'
import { signInAtScreen } from '../support/keeplane'
import { CLEAN, PERSONAL, closeWorld, detectionSetting, fixture, heldMessage, openWorld } from './world'

// EE-31 (E2E-31), Spec 005 ST20: "Off by default" and "Choose the class". Data
// classes are on and personal-data detection is installed. At Data classes the
// admin finds detection off, turns it on and then picks another class under
// Handle it as. A developer's request carrying personal data is sent at each
// step to a model approved for Internal only and to one approved for Public only.

test('EE-31: an admin turns on personal-data detection and chooses the class detected requests are handled as', async ({ page }) => {
  test.setTimeout(1_200_000)
  const world = await openWorld('e31', [{ key: 'internal', classes: ['Internal'] }, { key: 'public', classes: ['Public'] }])
  const personal = fixture(PERSONAL.email)
  const clean = fixture(CLEAN.code)
  const open = world.names.public
  let passed = false
  try {
    // Given: data classes are on and detection is installed but off, handling as Confidential.
    expect(await detectionSetting(world.admin)).toEqual({ enabled: false, class_id: 'confidential', available: true })
    await signInAtScreen(page)
    await page.goto('/app/data-classes')
    await expect(page.getByRole('heading', { name: 'Data classes' })).toBeVisible()
    const detect = page.getByRole('switch', { name: 'Detect personal data in requests' })
    const handleAs = page.getByLabel('Handle it as', { exact: true })
    await expect(page.getByRole('heading', { name: 'Personal data in requests' })).toBeVisible()

    // Then (Off by default): the switch is off, nothing says it isn't installed,
    // and a request with personal data goes to a model approved only for Public.
    await expect(detect).not.toBeChecked()
    await expect(page.getByText("Personal-data detection isn't installed.")).toHaveCount(0)
    await expect(handleAs).toHaveValue('confidential')
    let before = world.counts()
    const off = await world.send('public', personal.text)
    expect(off.status, 'a request with personal data while detection is off').toBe(200)
    expect(world.counts().public - before.public).toBe(1)

    // When: the admin turns detection on.
    await detect.click()
    await expect(page.getByRole('status')).toHaveText('Personal-data detection turned on.')
    await expect(detect).toBeChecked()
    expect(await detectionSetting(world.admin)).toEqual({ enabled: true, class_id: 'confidential', available: true })

    // Then: a request with personal data is handled as Confidential, which neither model is approved for.
    before = world.counts()
    for (const key of ['internal', 'public']) {
      const held = await world.send(key, personal.text)
      expect(held.status, `${key} model, Confidential`).toBe(403)
      expect(held.error).toBe(heldMessage('Confidential', world.names[key]))
    }
    expect(world.counts(), 'nothing reached either model').toEqual(before)

    // When: the admin picks Internal under Handle it as.
    await handleAs.selectOption({ label: 'Internal' })
    await expect(page.getByRole('status')).toHaveText('Detected requests are handled as Internal.')
    await expect(handleAs).toHaveValue('internal')
    expect(await detectionSetting(world.admin)).toEqual({ enabled: true, class_id: 'internal', available: true })

    // Then: the same request goes to the model approved for Internal and is refused for the other.
    before = world.counts()
    const taken = await world.send('internal', personal.text)
    expect(taken.status).toBe(200)
    expect(taken.answer).toBe('OK')
    const refused = await world.send('public', personal.text)
    expect(refused.status).toBe(403)
    expect(refused.error).toBe(heldMessage('Internal', open))
    const after = world.counts()
    expect([after.internal - before.internal, after.public - before.public]).toEqual([1, 0])
    // A request with no personal data is not held to any class.
    const calm = await world.send('public', clean.text)
    expect(calm.status).toBe(200)

    // Put back at the screen: detection off, handled as Confidential again.
    await handleAs.selectOption({ label: 'Confidential' })
    await expect(page.getByRole('status')).toHaveText('Detected requests are handled as Confidential.')
    await detect.click()
    await expect(page.getByRole('status')).toHaveText('Personal-data detection turned off.')
    await expect(detect).not.toBeChecked()
    expect(await detectionSetting(world.admin)).toEqual({ enabled: false, class_id: 'confidential', available: true })
    passed = true
  } finally {
    await closeWorld(world, passed)
  }
})
