import { expect, test } from '@playwright/test'
import { adminApi, change, signInAtScreen, suffix } from './support/keeplane'
import { StandInRunner } from './support/runner'
import {
  CONNECTION_ADDRESS, changeSlow, connectionNamed, connectionRow, connectionsTable, loaded, removeConnectionNamed,
} from './support/removal'

// AR-01, Provider connections at Models and routing: Add connection and Remove.
// Not one of the 39 user stories (see "Removal at the screen" in
// tests/e2e/user-story-cases.md). The connection has no key, so no key is typed
// and no provider is called. Test 1 adds a connection and removes it at the
// screen. Test 2 puts a model on a connection through the admin API (the
// stand-in runner answers as the provider) while the screen still shows the
// connection free: Remove is refused with Keeplane's sentence, the screen then
// turns Remove off and says why, and once the model is gone Remove works.

test('AR-01: an admin adds a connection and removes it with Remove, and Keeplane forgets it', async ({ page }) => {
  const admin = await adminApi()
  const name = `Ar01 ${suffix()}`
  let passed = false
  try {
    // Given: no connection with this name.
    expect(await connectionNamed(admin, name), 'no connection has this name yet').toBeUndefined()
    await signInAtScreen(page)
    await page.goto('/app/models')
    await loaded(connectionsTable(page), 'Loading connections')

    // When: the admin adds it at the Provider connections section.
    await page.getByRole('button', { name: 'Add connection', exact: true }).click()
    const add = page.getByRole('dialog', { name: 'Add connection' })
    await add.getByLabel('Name', { exact: true }).fill(name)
    await add.getByLabel('Address', { exact: true }).fill(CONNECTION_ADDRESS)
    await add.getByRole('button', { name: 'Add connection', exact: true }).click()
    await expect(page.getByRole('status')).toHaveText(`Added ${name}.`)
    await expect(add).toBeHidden()
    const row = connectionRow(page, name)
    await expect(row.getByRole('cell').nth(1)).toHaveText('OpenAI-compatible server')
    await expect(row.getByRole('cell').nth(2)).toHaveText(CONNECTION_ADDRESS)
    await expect(row.getByRole('cell').nth(3)).toHaveText('No key')
    await expect(row.getByRole('cell').nth(4)).toHaveText('None')
    expect(await connectionNamed(admin, name), 'Keeplane holds the connection').toMatchObject({ has_key: false, models: [] })

    // When: the admin chooses Remove and confirms.
    await expect(row.getByRole('button', { name: `Remove ${name}`, exact: true })).toBeEnabled()
    await row.getByRole('button', { name: `Remove ${name}`, exact: true }).click()
    const confirm = page.getByRole('dialog', { name: `Remove ${name}?` })
    await expect(confirm).toContainText("Keeplane forgets this connection's address.")
    await confirm.getByRole('button', { name: 'Remove connection', exact: true }).click()

    // Then: the screen says it is removed, and after a reload the row is still gone.
    await expect(page.getByRole('status')).toHaveText(`Removed ${name}.`)
    await expect(confirm).toBeHidden()
    await expect(row).toHaveCount(0)
    await page.reload()
    await loaded(connectionsTable(page), 'Loading connections')
    await expect(connectionRow(page, name)).toHaveCount(0)
    expect(await connectionNamed(admin, name), 'Keeplane no longer holds the connection').toBeUndefined()
    passed = true
  } finally {
    const failures: string[] = []
    await removeConnectionNamed(admin, name, failures)
    await admin.dispose()
    if (passed) expect(failures, 'restore').toEqual([])
    else if (failures.length) console.error('Also not put back: ' + failures.join('; '))
  }
})

test('AR-01: a connection that a model uses is not removed, and is removed once the model is gone', async ({ page }) => {
  test.setTimeout(300_000)
  const admin = await adminApi()
  const tag = suffix()
  const name = `Ar01u ${tag}`
  const model = `ar01-${tag}-m`
  const runner = await StandInRunner.start()
  let passed = false
  try {
    // Given: a connection no model uses, listed at the screen.
    expect(await connectionNamed(admin, name)).toBeUndefined()
    const made = await change(admin, 'POST', '/api/connections', { name, kind: 'openai_compatible', base_url: CONNECTION_ADDRESS })
    expect(made.status(), 'adding the connection through the API: ' + await made.text()).toBe(201)
    const connectionId = (await made.json()).id as string
    await signInAtScreen(page)
    await page.goto('/app/models')
    await loaded(connectionsTable(page), 'Loading connections')
    const row = connectionRow(page, name)
    const remove = row.getByRole('button', { name: `Remove ${name}`, exact: true })
    await expect(row.getByRole('cell').nth(4)).toHaveText('None')
    await expect(remove).toBeEnabled()

    // When: a model is put on the connection while the screen still shows it free (through the admin API;
    // the stand-in runner answers as the provider), and the admin chooses Remove and confirms.
    runner.serve('up-' + model, 8192)
    const added = await changeSlow(admin, 'POST', '/api/models', { name: model, model: 'up-' + model, connection: connectionId, approved_classes: [] })
    expect(added.status(), 'adding the model on the connection: ' + await added.text()).toBe(200)
    expect((await connectionNamed(admin, name))?.models, 'the model is on the connection').toEqual([model])
    await remove.click()
    const confirm = page.getByRole('dialog', { name: `Remove ${name}?` })
    await confirm.getByRole('button', { name: 'Remove connection', exact: true }).click()

    // Then: Keeplane keeps the connection and says models still use it; the screen then lists the model and turns Remove off.
    await expect(confirm.getByRole('alert')).toHaveText('Models still use this connection. Remove them first.')
    await confirm.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(confirm).toBeHidden()
    await page.reload()
    await loaded(connectionsTable(page), 'Loading connections')
    await expect(row.getByRole('cell').nth(4)).toHaveText(model)
    await expect(remove).toBeDisabled()
    await expect(row).toContainText(`1 model uses this connection (${model}). Remove it first.`)
    expect(await connectionNamed(admin, name), 'the connection is kept').toMatchObject({ id: connectionId, models: [model] })

    // When: the model is gone (through the admin API), the admin removes the connection.
    const gone = await changeSlow(admin, 'DELETE', `/api/models/${model}/setup`)
    expect(gone.status(), 'removing the model through the API: ' + await gone.text()).toBe(200)
    await expect.poll(async () => (await connectionNamed(admin, name))?.models, { timeout: 60_000 }).toEqual([])
    await page.reload()
    await loaded(connectionsTable(page), 'Loading connections')
    await expect(row.getByRole('cell').nth(4)).toHaveText('None')
    await expect(remove).toBeEnabled()
    await remove.click()
    await page.getByRole('dialog', { name: `Remove ${name}?` }).getByRole('button', { name: 'Remove connection', exact: true }).click()

    // Then: it is removed, and after a reload the row is still gone.
    await expect(page.getByRole('status')).toHaveText(`Removed ${name}.`)
    await expect(row).toHaveCount(0)
    await page.reload()
    await loaded(connectionsTable(page), 'Loading connections')
    await expect(connectionRow(page, name)).toHaveCount(0)
    expect(await connectionNamed(admin, name)).toBeUndefined()
    passed = true
  } finally {
    const failures: string[] = []
    try {
      await runner.stop()
    } catch {
      failures.push('the stand-in runner did not stop')
    }
    await removeConnectionNamed(admin, name, failures)
    await admin.dispose()
    if (passed) expect(failures, 'restore').toEqual([])
    else if (failures.length) console.error('Also not put back: ' + failures.join('; '))
  }
})

// CONTROL (removed before the final head): the same screen, but Remove is chosen and not confirmed,
// then the notice of a removal is expected. It must fail, which shows the assertions can fail.
test('AR-01: control, Remove chosen and not confirmed (fails by design)', async ({ page }) => {
  const admin = await adminApi()
  const name = `Ar01c ${suffix()}`
  try {
    const made = await change(admin, 'POST', '/api/connections', { name, kind: 'openai_compatible', base_url: CONNECTION_ADDRESS })
    expect(made.status(), 'adding the connection through the API').toBe(201)
    await signInAtScreen(page)
    await page.goto('/app/models')
    await loaded(connectionsTable(page), 'Loading connections')
    await connectionRow(page, name).getByRole('button', { name: `Remove ${name}`, exact: true }).click()
    await expect(page.getByRole('dialog', { name: `Remove ${name}?` })).toBeVisible()
    await expect(page.getByRole('status')).toHaveText(`Removed ${name}.`)
  } finally {
    const failures: string[] = []
    await removeConnectionNamed(admin, name, failures)
    await admin.dispose()
    if (failures.length) console.error('Also not put back: ' + failures.join('; '))
  }
})
