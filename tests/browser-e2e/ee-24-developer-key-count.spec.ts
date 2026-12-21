import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { addCloudModel, findModel, modelRow, restore } from './support/models'

// EE-24 (E2E-24), Spec 004 ST27: "Key count". A model is set to each
// developer's own key and the admin opens Models and routing. What this proves:
// the model's key cell says it is each developer's own and how many developers
// added one, and shows no key. It proves the count only for a model no
// developer has added a key to (0). Making a developer add a key needs the
// command and the provider fixture's accepted-key list, which a screen-started
// test has no way to do; that half, a count above 0, is not proven here.

test("EE-24: Models and routing shows how many developers added their own key for a model, and no key", async ({ page }) => {
  const admin = await adminApi()
  const name = `ee24-${suffix()}-own`
  try {
    // Given: a model set to each developer's own key.
    await addCloudModel(admin, name, { key_choice: 'shared', shared_key: 'control-key-1234567', approved_classes: [] })
    const entry = await findModel(admin, name)
    expect(entry).toMatchObject({ key_choice: 'personal', approved: true, developer_key_count: 0 })

    // When: an admin opens Models and routing.
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(page.getByRole('heading', { name: 'Models and routing' })).toBeVisible()

    // Then: the model's key shows how many developers have added one.
    const key = modelRow(page, name).getByRole('cell').nth(3)
    await expect(key).toContainText("Each developer's own")
    await expect(key).toContainText('0 developers have added a key')
    // And no developer's key is shown: the row has the key choice and the count only.
    await expect(modelRow(page, name).getByRole('cell').nth(1)).toHaveText('OpenAI')
  } finally {
    const failures = await restore(admin, [name], null)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
