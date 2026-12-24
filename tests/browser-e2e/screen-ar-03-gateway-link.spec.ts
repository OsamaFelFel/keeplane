import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { addCloudModel, cloudProviderKey } from './support/models'
import { finishRouting } from './support/routing'

// AR-03, the gateway connection the admin sees. Not one of the user stories (see
// "The gateway connection at the screen" in tests/e2e/user-story-cases.md). The preview's link
// is on TLS with port 3000 still open. A model is set up first, so that the
// gateway has checks to send.

test('AR-03: an admin sees that the gateway connection is encrypted, port 3000 open and both expiry dates', async ({ page }) => {
  test.setTimeout(300_000)
  const admin = await adminApi()
  const name = `ar03-${suffix()}`
  let passed = false
  try {
    // Given: a model is set up and the gateway has loaded its check.
    await addCloudModel(admin, name, { key_choice: 'shared', shared_key: cloudProviderKey(), approved_classes: [] })
    await expect.poll(async () => (await (await admin.get('/api/gateway-link')).json()).state, {
      message: 'the gateway connection did not become encrypted', timeout: 240_000, intervals: [5_000],
    }).toBe('ok')

    // When: an admin opens Models and routing.
    await signInAtScreen(page)
    await page.goto('/app/models')

    // Then: the section says encrypted, the plain port open, and both dates.
    const section = page.getByRole('region', { name: 'Gateway connection' })
    await expect(section).toContainText('Encrypted: the gateway calls Keeplane over TLS.')
    await expect(section).toContainText('Port 3000 is still open to the gateway.')
    await expect(section).toContainText("The app's certificate expires on")
    await expect(section).toContainText('The certificate authority expires on')
    await expect(section.getByRole('alert')).toHaveCount(0)
    passed = true
  } finally {
    await finishRouting(admin, { models: [name], passed })
  }
})
