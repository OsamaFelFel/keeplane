import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { addButton, addCloudModel, cloudProviderKey, findModel, finish, listModels, modelRow, openAddModel, RUNNER_ADDRESS, startProvider, stopProvider, typeKey } from './support/models'
import { StandInRunner } from './support/runner'

// EE-04 (E2E-04), Spec 004 ST10: "The model doesn't answer", "Already added".
// The admin tries to add a model that can't be added and reads why, with
// nothing saved. The refusals are Keeplane's own: the stand-in runner is
// stopped after the model was found, the preview's cloud-provider fixture is
// stopped (both faults, put back and checked), a key the fixture refuses, and a
// name already added. Not covered here: "The gateway doesn't register the
// model", which needs the gateway itself to fail in the middle of an add.


const TRY_AGAIN = 'Nothing was saved. Check the details and try again.'

test("EE-04: a local runner that stops answering is shown as not added, with its entries kept and nothing saved", async ({ page }) => {
  const admin = await adminApi()
  const name = `ee04-${suffix()}-run`
  const runner = await StandInRunner.start()
  let stopped = false
  let passed = false
  try {
    const before = (await listModels(admin)).map(model => model.id)
    runner.serve(name, 8192)
    await signInAtScreen(page)
    const dialog = await openAddModel(page)
    await dialog.getByLabel('Runner address').fill(RUNNER_ADDRESS)
    await dialog.getByRole('button', { name: 'Find models' }).click()
    await dialog.getByLabel('Model', { exact: true }).selectOption(name)

    // The runner stops answering before the admin adds the model.
    await runner.stop()
    stopped = true
    await addButton(dialog).click()

    // The dialog stays open with the entries, and says why.
    const failure = dialog.getByRole('alert').filter({ hasText: `${name} wasn't added` })
    await expect(failure).toBeVisible({ timeout: 60_000 })
    await expect(failure).toContainText(`The runner at ${RUNNER_ADDRESS} didn't answer. ${TRY_AGAIN}`)
    await expect(dialog).toBeVisible()
    await expect(dialog.getByLabel('Runner address')).toHaveValue(RUNNER_ADDRESS)
    await expect(dialog.getByLabel('Model', { exact: true })).toHaveValue(name)

    // Nothing was saved.
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(modelRow(page, name)).toHaveCount(0)
    expect((await listModels(admin)).map(model => model.id)).toEqual(before)
    passed = true
  } finally {
    if (!stopped) await runner.stop()
    await finish(admin, [name], null, passed)
  }
})

test('EE-04: a cloud model whose key the provider refuses is shown as not added, with its entries kept and nothing saved', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee04-${suffix()}-key`
  let passed = false
  try {
    const before = (await listModels(admin)).map(model => model.id)
    await signInAtScreen(page)
    const dialog = await openAddModel(page)
    await dialog.getByLabel('Provider', { exact: true }).selectOption('openai')
    await dialog.getByLabel('Model', { exact: true }).fill(name)
    // A key the preview's provider does not accept (not a real key of anyone).
    await typeKey(dialog.getByLabel('Shared key', { exact: true }), `not-accepted-${suffix()}-${suffix()}`)
    await addButton(dialog).click()

    const failure = dialog.getByRole('alert').filter({ hasText: `${name} wasn't added` })
    await expect(failure).toBeVisible({ timeout: 60_000 })
    await expect(failure).toContainText(`OpenAI refused the key (status 401). ${TRY_AGAIN}`)
    await expect(dialog).toBeVisible()
    await expect(dialog.getByLabel('Model', { exact: true })).toHaveValue(name)
    await expect(dialog.getByLabel('Provider', { exact: true })).toHaveValue('openai')

    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(modelRow(page, name)).toHaveCount(0)
    expect((await listModels(admin)).map(model => model.id)).toEqual(before)
    passed = true
  } finally {
    await finish(admin, [name], null, passed)
  }
})

test('EE-04: a cloud provider that stops answering is shown as not added, with its entries kept and nothing saved', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee04-${suffix()}-down`
  let passed = false
  let providerBack = true
  try {
    const before = (await listModels(admin)).map(model => model.id)
    await signInAtScreen(page)
    const dialog = await openAddModel(page)
    await dialog.getByLabel('Provider', { exact: true }).selectOption('openai')
    await dialog.getByLabel('Model', { exact: true }).fill(name)
    await typeKey(dialog.getByLabel('Shared key', { exact: true }), cloudProviderKey())

    // The provider stops answering before the admin adds the model.
    providerBack = false
    await stopProvider()
    await addButton(dialog).click()

    const failure = dialog.getByRole('alert').filter({ hasText: `${name} wasn't added` })
    await expect(failure).toBeVisible({ timeout: 90_000 })
    await expect(failure).toContainText(`OpenAI didn't answer. ${TRY_AGAIN}`)
    await expect(dialog).toBeVisible()
    await expect(dialog.getByLabel('Model', { exact: true })).toHaveValue(name)

    providerBack = await startProvider()
    expect(providerBack, 'the provider fixture answers again').toBe(true)
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(modelRow(page, name)).toHaveCount(0)
    expect((await listModels(admin)).map(model => model.id)).toEqual(before)
    passed = true
  } finally {
    const more: string[] = []
    if (!providerBack && !(await startProvider())) more.push('the provider fixture was not put back')
    await finish(admin, [name], null, passed, more)
  }
})

test('EE-04: adding a model that is already added shows it on the Model field and saves nothing', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee04-${suffix()}-dup`
  const key = cloudProviderKey()
  let passed = false
  try {
    // Given: a model already added from a provider.
    await addCloudModel(admin, name, { key_choice: 'shared', shared_key: key, approved_classes: [] })
    const before = await findModel(admin, name)
    expect(before, 'the model is added before the admin tries again').toBeDefined()
    const listed = (await listModels(admin)).map(model => model.id)
    await signInAtScreen(page)

    await page.goto('/app/models')
    await expect(modelRow(page, name)).toHaveCount(1)

    // When: an admin adds the same model from the same provider.
    const dialog = await openAddModel(page)
    await dialog.getByLabel('Provider', { exact: true }).selectOption('openai')
    await dialog.getByLabel('Model', { exact: true }).fill(name)
    await typeKey(dialog.getByLabel('Shared key', { exact: true }), key)
    await addButton(dialog).click()

    // Then: the Model field shows "[Model] from [Provider] is already added." and nothing is saved.
    await expect(dialog.getByRole('alert').filter({ hasText: `${name} from OpenAI is already added.` })).toBeVisible({ timeout: 60_000 })
    await expect(dialog).toBeVisible()
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(modelRow(page, name)).toHaveCount(1)
    expect((await listModels(admin)).map(model => model.id)).toEqual(listed)
    expect(await findModel(admin, name)).toEqual(before)
    passed = true
  } finally {
    await finish(admin, [name], null, passed)
  }
})
