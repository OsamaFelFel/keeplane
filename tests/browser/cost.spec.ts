import { expect, test, type Page } from '@playwright/test'

const row = (over: Record<string, unknown>) => ({
  connection: { id: 'c1', name: 'Main' }, provider_model: 'p-model', models: ['ergo'],
  estimate_usd: '1.5', estimate_partial: false, no_price: false, confirmed_usd: null, confirmed_requests: 0, requests: 10,
  estimate_of_confirmed_usd: null, difference_usd: null, differs: false, status: 'estimate_only', confirmed_by: [], report_received_at: null,
  ...over,
})

function answer(period: string) {
  const label = period === 'today' ? 'Today' : period === 'last_month' ? 'Last month' : 'This month'
  return {
    period: { first: '2026-12-01', last: '2026-12-21' }, price_list_date: '2026-12-01',
    rows: [
      row({ connection: { id: 'a', name: 'Answers conn' }, models: [`answers-${label}`], estimate_usd: '2.00', confirmed_usd: '2.00', confirmed_requests: 10, status: 'confirmed_by_answers' }),
      row({ connection: { id: 'b', name: 'Partial conn' }, models: ['partial-model'], estimate_usd: '3.00', confirmed_usd: '1.25', confirmed_requests: 4, requests: 9, status: 'partly_confirmed' }),
      row({ connection: { id: 'c', name: 'Differs conn' }, models: ['differs-model'], estimate_usd: '10.00', confirmed_usd: '12.00', confirmed_requests: 10, difference_usd: '2.00', differs: true, status: 'differs' }),
      row({ connection: { id: 'd', name: 'Report conn' }, models: ['report-model'], estimate_usd: '0.004', confirmed_usd: '0.004', confirmed_requests: 10, status: 'confirmed_by_report', report_received_at: '2026-12-20' }),
      row({ connection: { id: 'e', name: 'Estimate conn' }, models: ['estimate-model'], estimate_usd: '0.5', status: 'estimate_only', per_developer: [{ user: 'alice', usd: '0.1' }] }),
    ],
    connections: [
      { id: 'a', name: 'Answers conn', kind: 'anthropic', confirmed_by: 'answers', covers: null, received_at: null },
      { id: 'd', name: 'Report conn', kind: 'openai', confirmed_by: 'uploaded_reports', covers: { first: '2026-12-01', last: '2026-12-19' }, received_at: '2026-12-20T09:30:00Z' },
      { id: 'e', name: 'Estimate conn', kind: 'openai_compatible', confirmed_by: 'none', covers: null, received_at: null },
    ],
  }
}

type Seen = { periods: string[]; posts: { connection: string; text: string }[] }

async function mockCost(page: Page, upload: { status: number; body: unknown } = { status: 200, body: { days: { first: '2026-12-01', last: '2026-12-01', count: 1 }, models: ['m'], rows: 1, unmatched_models: [] } }) {
  const seen: Seen = { periods: [], posts: [] }
  await page.route('**/api/identity', route => route.fulfill({ json: { id: 'admin', username: 'first-admin', role: 'admin' } }))
  await page.route('**/api/auth-options', route => route.fulfill({ json: { csrf_token: 't' } }))
  await page.route(url => url.pathname === '/api/cost', route => {
    const period = new URL(route.request().url()).searchParams.get('period') ?? ''
    seen.periods.push(period)
    return route.fulfill({ json: answer(period) })
  })
  await page.route(url => url.pathname === '/api/cost/reports', route => {
    expect(route.request().headers()['x-keeplane-action']).toBe('1')
    seen.posts.push(route.request().postDataJSON())
    return route.fulfill({ status: upload.status, json: upload.body })
  })
  return seen
}

const file = (text: string) => ({ name: 'report.csv', mimeType: 'text/csv', buffer: Buffer.from(text) })

test('COST-BR-01: every row state on the canvas, the footer, and no per-developer figure', async ({ page }) => {
  await mockCost(page)
  await page.goto('/app/cost')
  await expect(page.getByRole('heading', { name: 'Cost', exact: true })).toBeVisible()
  const table = page.getByRole('region', { name: 'Cost by connection and model' })
  await expect(table.getByRole('row', { name: /Answers conn/ })).toContainText("Confirmed by the provider's answers")
  await expect(table.getByRole('row', { name: /Partial conn/ })).toContainText('$1.25 (4 of 9 requests)')
  await expect(table.getByRole('row', { name: /Partial conn/ })).toContainText('Not known yet')
  await expect(table.getByRole('row', { name: /Differs conn/ })).toContainText('$2.00 more')
  await expect(table.getByRole('row', { name: /Report conn/ })).toContainText("Confirmed by the provider's report of 20 December 2026")
  await expect(table.getByRole('row', { name: /Estimate conn/ })).toContainText('Not confirmed')
  await expect(table.getByRole('row', { name: /Estimate conn/ })).toContainText('Estimate only')
  await expect(page.getByText('Why', { exact: true })).toHaveCount(0)
  await expect(page.getByText(/Estimates use the price list of 1 December 2026\./)).toBeVisible()
  await expect(page.getByText(/alice/)).toHaveCount(0)
  const confirmed = page.getByRole('region', { name: 'How each connection is confirmed' })
  await expect(confirmed.getByRole('row', { name: /Answers conn/ })).toContainText('Nothing to do')
  await expect(confirmed.getByRole('row', { name: /Report conn/ })).toContainText('Covers 1 December 2026 to 19 December 2026')
  await expect(confirmed.getByRole('row', { name: /Estimate conn/ })).toContainText('No report')
})

test('COST-BR-02: the period select asks for the chosen period', async ({ page }) => {
  const seen = await mockCost(page)
  await page.goto('/app/cost')
  await expect(page.getByText('answers-This month')).toBeVisible()
  await page.getByLabel('Show').selectOption('Last month')
  await expect(page.getByText('answers-Last month')).toBeVisible()
  await page.getByLabel('Show').selectOption('Today')
  await expect(page.getByText('answers-Today')).toBeVisible()
  expect(seen.periods).toEqual(['this_month', 'last_month', 'today'])
})

test('COST-BR-07: an accepted upload sends the file text, closes the dialog and reloads both tables', async ({ page }) => {
  const seen = await mockCost(page)
  await page.goto('/app/cost')
  await page.getByRole('button', { name: 'Upload report for Estimate conn' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('heading', { name: 'Upload report' })).toBeVisible()
  await expect(dialog).toContainText('For Estimate conn. The newest figures replace older ones for the same days.')
  await dialog.getByLabel('Report file').setInputFiles(file('day,model,cost_usd\n2026-12-01,m,1\n'))
  await dialog.getByRole('button', { name: 'Upload report' }).click()
  await expect(dialog).toBeHidden()
  expect(seen.posts).toEqual([{ connection: 'e', text: 'day,model,cost_usd\n2026-12-01,m,1\n' }])
  expect(seen.periods).toEqual(['this_month', 'this_month'])
})

test('COST-BR-04: a refused upload shows the reason and changes nothing', async ({ page }) => {
  const seen = await mockCost(page, { status: 400, body: { error: "The report wasn't read", reason: 'Line 2: cost_usd is not a number' } })
  await page.goto('/app/cost')
  await page.getByRole('button', { name: 'Upload report for Estimate conn' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Report file').setInputFiles(file('nonsense'))
  await dialog.getByRole('button', { name: 'Upload report' }).click()
  await expect(dialog.getByRole('alert')).toContainText("The report wasn't read")
  await expect(dialog.getByRole('alert')).toContainText('Line 2: cost_usd is not a number. Nothing was saved. Check the details and try again.')
  await expect(dialog).toBeVisible()
  expect(seen.periods).toEqual(['this_month'])
})

test('COST-BR-05: a file over 60 KiB is refused before anything is sent', async ({ page }) => {
  const seen = await mockCost(page)
  await page.goto('/app/cost')
  await page.getByRole('button', { name: 'Upload report for Estimate conn' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Report file').setInputFiles(file('x'.repeat(60 * 1024 + 1)))
  await dialog.getByRole('button', { name: 'Upload report' }).click()
  await expect(dialog.getByRole('alert')).toContainText('The file is too large; upload fewer days')
  expect(seen.posts).toEqual([])
})

test('COST-BR-06: at 320px the page and the dialog stay inside the viewport', async ({ page }) => {
  await mockCost(page, { status: 400, body: { error: "The report wasn't read", reason: 'Line 2: cost_usd is not a number' } })
  await page.setViewportSize({ width: 320, height: 800 })
  await page.goto('/app/cost')
  await expect(page.getByText('answers-This month')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await page.getByRole('button', { name: 'Upload report for Estimate conn' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Report file').setInputFiles(file('nonsense'))
  await dialog.getByRole('button', { name: 'Upload report' }).click()
  await expect(dialog.getByRole('alert')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  expect(await dialog.evaluate(node => node.scrollWidth)).toBeLessThanOrEqual(320)
  const box = await dialog.boundingBox()
  expect(box!.x).toBeGreaterThanOrEqual(0)
  expect(box!.x + box!.width).toBeLessThanOrEqual(320)
})

test.describe('in a time zone west of UTC', () => {
  test.use({ timezoneId: 'America/Los_Angeles' })
  test('COST-BR-08: a day the server names stays that day', async ({ page }) => {
    await mockCost(page)
    await page.goto('/app/cost')
    await expect(page.getByRole('row', { name: /Report conn/ }).first()).toContainText('20 December 2026')
    await expect(page.getByText(/Estimates use the price list of 1 December 2026\./)).toBeVisible()
    await expect(page.getByRole('row', { name: /Report conn/ }).last()).toContainText('Covers 1 December 2026 to 19 December 2026')
  })
})
