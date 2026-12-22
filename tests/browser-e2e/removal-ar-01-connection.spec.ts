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
// screen. Test 2 uses a connection that a model uses (set up through the admin
// API with the stand-in runner): Remove is off and says why; once the model is
// gone, Remove works.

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

test('AR-01: a connection that a model uses cannot be removed, and can once the model is gone', async ({ page }) => {
  test.setTimeout(300_000)
  const admin = await adminApi()
  const tag = suffix()
  const name = `Ar01u ${tag}`
  const model = `ar01-${tag}-m`
  const runner = await StandInRunner.start()
  let passed = false
  try {
    // Given: a connection with a model on it (set up through the admin API; the runner is a stand-in).
    expect(await connectionNamed(admin, name)).toBeUndefined()
    const made = await change(admin, 'POST', '/api/connections', { name, kind: 'openai_compatible', base_url: CONNECTION_ADDRESS })
    expect(made.status(), 'adding the connection through the API: ' + await made.text()).toBe(201)
    const connectionId = (await made.json()).id as string
    runner.serve('up-' + model, 8192)
    const added = await changeSlow(admin, 'POST', '/api/models', { name: model, model: 'up-' + model, connection: connectionId, approved_classes: [] })
    expect(added.status(), 'adding the model on the connection: ' + await added.text()).toBe(200)
    expect((await connectionNamed(admin, name))?.models, 'the model is on the connection').toEqual([model])
    await signInAtScreen(page)
    await page.goto('/app/models')
    await loaded(connectionsTable(page), 'Loading connections')

    // Then: Remove is off and the row says which model uses the connection.
    const row = connectionRow(page, name)
    await expect(row.getByRole('cell').nth(4)).toHaveText(model)
    const remove = row.getByRole('button', { name: `Remove ${name}`, exact: true })
    await expect(remove).toBeDisabled()
    await expect(row).toContainText(`1 model uses this connection (${model}). Remove it first.`)
    expect(await connectionNamed(admin, name), 'the connection is kept').toMatchObject({ id: connectionId, models: [model] })

    // When: the model is removed (the Given of the next step), the screen lists the connection as free.
    const gone = await changeSlow(admin, 'DELETE', `/api/models/${model}/setup`)
    expect(gone.status(), 'removing the model through the API: ' + await gone.text()).toBe(200)
    await expect.poll(async () => (await connectionNamed(admin, name))?.models, { timeout: 60_000 }).toEqual([])
    await page.reload()
    await loaded(connectionsTable(page), 'Loading connections')
    await expect(row.getByRole('cell').nth(4)).toHaveText('None')
    await expect(remove).toBeEnabled()
    await remove.click()
    const confirm = page.getByRole('dialog', { name: `Remove ${name}?` })
    await confirm.getByRole('button', { name: 'Remove connection', exact: true }).click()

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
