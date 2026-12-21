import { expect, test, type Page } from '@playwright/test'
import { adminApi, change, signInAtScreen } from './support/keeplane'
import { auditKinds, auditOptions, expectAuditOptionsOff, type AuditKind } from './support/classes-audit'

// EE-34 (E2E-34), Spec 006 ST21: "After install" and "One kind only". Nothing
// is recorded at the start, and at the Audit screen the admin turns each kind
// on by itself: the other kinds with a switch stay off. Break-glass sign-ins
// have a switch that is on and cannot be changed. The admin turns each kind off
// again at the screen, and the test checks that all three are off at the end.

const labels: Record<AuditKind, string> = {
  settings: 'Changes to models, routing and data classes',
  held_requests: 'Requests held back by personal-data detection',
  model_answers: 'Which model each request was sent to',
}

async function expectOnly(page: Page, on: AuditKind | null) {
  for (const kind of auditKinds) {
    const control = page.getByRole('switch', { name: labels[kind], exact: true })
    if (kind === on) await expect(control).toBeChecked()
    else await expect(control).not.toBeChecked()
  }
}

test('EE-34: Audit starts with the three kinds off and each can be switched on by itself', async ({ page }) => {
  const admin = await adminApi()
  try {
    await expectAuditOptionsOff(admin)
    await signInAtScreen(page)
    await page.goto('/app/audit')
    await expect(page.getByRole('heading', { name: 'Audit', exact: true })).toBeVisible()

    // After install: the three are off; break-glass sign-ins are recorded, with no switch to turn off.
    const breakGlass = page.getByRole('switch', { name: 'Sign-ins with the break-glass admin' })
    await expect(page.getByRole('switch', { name: labels.settings, exact: true })).toBeEnabled()
    await expectOnly(page, null)
    await expect(breakGlass).toBeChecked()
    await expect(breakGlass).toBeDisabled()
    await expect(page.getByText('Break-glass sign-ins are always recorded. The rest are off until you turn them on.')).toBeVisible()
    expect(Object.keys(await auditOptions(admin)).sort(), 'the API offers no break-glass switch').toEqual(['held_requests', 'model_answers', 'settings'])

    // One kind only, for each kind in turn.
    for (const kind of auditKinds) {
      const control = page.getByRole('switch', { name: labels[kind], exact: true })
      await control.click()
      await expect(page.getByRole('status')).toHaveText('Recording turned on.')
      await expectOnly(page, kind)
      expect(await auditOptions(admin), `only ${kind} is on`).toEqual({ settings: false, held_requests: false, model_answers: false, [kind]: true })
      await page.reload()
      await expect(control).toBeEnabled()
      await expectOnly(page, kind)
      await expect(breakGlass).toBeChecked()

      await control.click()
      await expect(page.getByRole('status')).toHaveText('Recording turned off.')
      await expectOnly(page, null)
    }
    await expectAuditOptionsOff(admin)
  } finally {
    const failures: string[] = []
    for (const kind of auditKinds) {
      const response = await change(admin, 'PUT', `/api/audit/options/${kind}`, { enabled: false })
      if (response.status() !== 200) failures.push(`${kind} switch returned ${response.status()}`)
    }
    const after = await auditOptions(admin)
    if (auditKinds.some(kind => after[kind])) failures.push('a switch is still on')
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
