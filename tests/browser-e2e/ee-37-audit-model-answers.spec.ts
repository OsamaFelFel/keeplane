import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { StandInRunner } from './support/runner'
import {
  addModel, auditRecords, createDeveloper, expectAuditOptionsOff, openAudit, registerProject, removeDeveloper,
  removeModelSetup, restoreOffState, setAuditOption, classMode, type Developer,
} from './support/classes-audit'

// EE-37 (E2E-37), Spec 006 ST21: "Model answers". Recording of model answers is
// on (the Given) and a model is set up from the stand-in runner. A developer's
// session sends requests through the guarded gateway, as the command does; the
// last one is sent after the stand-in is stopped, so it fails. At the Audit
// screen, Show Model answers lists a record for each request: when, the model,
// the developer and the project, with no prompt or answer text. No provider is
// called; a real model is never needed.

const gateway = `http://127.0.0.1:${process.env.KEEPLANE_RUNTIME_PORT ?? '5000'}/v1/chat/completions`
// Adding a model after another was removed can wait for the enroller's hold of
// about 3 minutes and 16 seconds (see the order rule), so allow for it.
const ENROLL_LIMIT_MS = 360_000

async function send(developer: Developer, project: string, model: string, prompt: string) {
  try {
    const response = await fetch(gateway, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + developer.token, 'X-Keeplane-Project-ID': project },
      body: JSON.stringify({ model, messages: [{ role: 'user', content: prompt }], max_tokens: 8 }),
      signal: AbortSignal.timeout(90_000),
    })
    return { status: response.status, body: await response.text() }
  } catch {
    return { status: 0, body: '' }
  }
}

test('EE-37: Audit records each request sent to a model, with no prompt or answer text', async ({ page }) => {
  test.setTimeout(540_000)
  const admin = await adminApi()
  const tag = suffix()
  const model = `ee37-${tag}-m`
  const projectName = `ee37-project-${tag}`
  const secret = `ee37-prompt-${tag}-private-words`
  const originalMode = await classMode(admin)
  const runner = await StandInRunner.start()
  let developer: Developer | null = null
  let modelAdded = false
  let runnerStopped = false
  try {
    await expectAuditOptionsOff(admin)
    await setAuditOption(admin, 'model_answers', true)
    developer = await createDeveloper(admin, 'ee37-dev')
    const projectId = await registerProject(developer, projectName)
    await addModel(admin, runner, model)
    modelAdded = true

    // Adding the model made Keeplane check the runner with a request of its own,
    // so count the stand-in's requests from here on.
    const answeredBefore = runner.completions
    const recordCount = async () => (await auditRecords(admin, 'model_answers', projectName)).total
    expect(await recordCount(), 'no record before a request is sent').toBe(0)

    // Wait until the model is enrolled: the first request is answered by the stand-in.
    // A request refused before that writes no record.
    const deadline = Date.now() + ENROLL_LIMIT_MS
    let first = await send(developer, projectId, model, secret)
    while (first.status !== 200 && Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 3_000))
      first = await send(developer, projectId, model, secret)
    }
    expect(first.status, 'the model was enrolled and answered').toBe(200)
    expect(runner.completions - answeredBefore, 'the first request reached the stand-in once').toBe(1)
    expect(await recordCount(), 'one record for the first request').toBe(1)

    // When: two more requests are sent and answered, then one is sent that fails.
    for (let count = 2; count <= 3; count += 1) {
      expect((await send(developer, projectId, model, secret)).status).toBe(200)
      expect(runner.completions - answeredBefore).toBe(count)
      expect(await recordCount(), `${count} records for ${count} requests`).toBe(count)
    }
    await runner.stop()
    runnerStopped = true
    const failed = await send(developer, projectId, model, secret)
    expect(failed.status, 'the last request fails: the model is not answering').not.toBe(200)
    // A request that later fails still has its record (a retry of it may add more, never fewer).
    expect(await recordCount(), 'the failed request has a record').toBeGreaterThanOrEqual(4)

    // Then: at the Audit screen, one record for each request sent.
    await signInAtScreen(page)
    await openAudit(page, 'Model answers', projectName)
    const rows = page.getByRole('region', { name: 'Audit records table' }).locator('tbody').getByRole('row').filter({ hasText: projectName })
    const sent = `Request in ${projectName} sent to ${model}`
    await expect(rows.first()).toBeVisible()
    const stored = await auditRecords(admin, 'model_answers', projectName)
    expect(stored.total, 'a record for each request sent, the failed one included').toBeGreaterThanOrEqual(4)
    test.info().annotations.push({ type: 'records', description: `${stored.total} records for 4 requests` })
    await expect(page.getByText(new RegExp(`^Showing 1–${Math.min(stored.total, 25)} of ${stored.total} records$`))).toBeVisible()
    await expect(rows).toHaveCount(Math.min(stored.total, 25))
    for (const row of await rows.all()) {
      await expect(row.getByRole('cell').nth(1)).toHaveText(developer.username)
      await expect(row.getByRole('cell').nth(2)).toHaveText(sent)
      expect((await row.getByRole('cell').nth(0).textContent())?.trim(), 'a time is shown').toMatch(/\d/)
    }
    for (const record of stored.records) {
      expect(record.who).toBe(developer.username)
      expect(record.what).toBe(sent)
      expect(record.when).toMatch(/\+00:00$/)
    }
    // No prompt or answer text: the prompt's words find nothing, and no record holds them or the answer.
    expect(JSON.stringify(await auditRecords(admin, 'all', projectName))).not.toContain(secret)
    await page.getByLabel('Search records').fill(secret)
    await expect(page.getByText('No records found.')).toBeVisible()
  } finally {
    const failures: string[] = []
    if (!runnerStopped) await runner.stop()
    if (modelAdded) await removeModelSetup(admin, model, failures)
    await removeDeveloper(admin, developer, failures)
    await restoreOffState(admin, failures, originalMode)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
