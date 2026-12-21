import { expect, test } from '@playwright/test'
import { adminApi, readJson, signInAtScreen, suffix } from './support/keeplane'
import { Developer } from './support/developer'
import { addCloudModel, finish, findModel, modelRow, pageText } from './support/models'

// EE-24 (E2E-24), Spec 004 ST27: "Key count". A model is set to each
// developer's own key. Two developers, each signed in with the real command
// (`keeplane login --device`), add a key with `keeplane keys set`; the
// preview's cloud-provider fixture accepts each key (marked by its hash only).
// The admin opens Models and routing after each step and reads the count.

test("EE-24: Models and routing shows how many developers added their own key for a model, and no key", async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const name = `ee24-${tag}-own`
  const first = new Developer(`ee24-${tag}-one`)
  const second = new Developer(`ee24-${tag}-two`)
  const developers = [first, second]
  let passed = false
  try {
    // Given: a model set to each developer's own key, and two developers signed in.
    await addCloudModel(admin, name, { key_choice: 'personal', approved_classes: [] })
    expect(await findModel(admin, name)).toMatchObject({ key_choice: 'personal', approved: true, developer_key_count: 0 })
    for (const developer of developers) {
      await developer.create(admin)
      await developer.signIn()
    }
    await signInAtScreen(page)

    async function keyCell() {
      // When: an admin opens Models and routing.
      await page.goto('/app/models')
      await expect(page.getByRole('heading', { name: 'Models and routing' })).toBeVisible()
      const cell = modelRow(page, name).getByRole('cell').nth(3)
      await expect(cell).toContainText("Each developer's own")
      return cell
    }

    // Then: the model's key shows how many developers have added one.
    await expect(await keyCell()).toContainText('0 developers have added a key')

    await first.addKey(name)
    await expect(await keyCell()).toContainText('1 developer has added a key')

    await second.addKey(name)
    await expect(await keyCell()).toContainText('2 developers have added a key')

    // And no developer's key is shown, on the page or in the model list.
    const text = await pageText(page)
    const listing = JSON.stringify(await readJson(admin, '/api/models'))
    for (const developer of developers) {
      expect(developer.keysAbsentFrom(text), 'a key is on the page').toBe(true)
      expect(developer.keysAbsentFrom(listing), 'a key is in the model list').toBe(true)
    }
    passed = true
  } finally {
    const more: string[] = []
    for (const developer of developers) more.push(...await developer.remove(admin))
    await finish(admin, [name], null, passed, more)
  }
})
