import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { CostPage } from '../../../components/admin-ui/src/features/cost/CostPage'
import { dollars } from '../../../components/admin-ui/src/features/cost/format'
import { fields } from '../../../components/admin-ui/src/features/cost/cost'
import { Shell } from '../../../components/admin-ui/src/app/Shell'

type Call = { method: string; path: string; body?: Record<string, unknown> }
type Answer = { status?: number; body: unknown }

const row = (over: Record<string, unknown>) => ({
  connection: { id: 'c1', name: 'Main' }, provider_model: 'p-model', models: ['ergo'],
  estimate_usd: '1.5', estimate_partial: false, no_price: false, confirmed_usd: null, confirmed_requests: 0, requests: 10,
  estimate_of_confirmed_usd: null, difference_usd: null, differs: false, status: 'estimate_only', confirmed_by: [], report_received_at: null,
  ...over,
})
const connection = (over: Record<string, unknown>) => ({ id: 'c1', name: 'Main', kind: 'anthropic', confirmed_by: 'none', covers: null, received_at: null, ...over })

const sample = {
  period: { first: '2026-12-01', last: '2026-12-21' }, price_list_date: '2026-12-01',
  rows: [
    row({ connection: { id: 'a', name: 'Answers' }, models: ['m-answers'], estimate_usd: '2.00', confirmed_usd: '2.00', confirmed_requests: 10, status: 'confirmed_by_answers' }),
    row({ connection: { id: 'b', name: 'Partial' }, models: ['m-partial'], estimate_usd: '3.00', confirmed_usd: '1.25', confirmed_requests: 4, requests: 9, status: 'partly_confirmed' }),
    row({ connection: { id: 'c', name: 'Differs' }, models: ['m-differs'], estimate_usd: '10.00', confirmed_usd: '12.00', confirmed_requests: 10, difference_usd: '2.00', differs: true, status: 'differs' }),
    row({ connection: { id: 'd', name: 'Report' }, models: ['m-report'], estimate_usd: '0.004', confirmed_usd: '0.004', confirmed_requests: 10, status: 'confirmed_by_report', report_received_at: '2026-12-20' }),
    row({ connection: { id: 'e', name: 'Estimate' }, models: ['m-estimate'], estimate_usd: '0.5', status: 'estimate_only' }),
    row({ connection: { id: 'f', name: 'Unpriced' }, models: [], provider_model: 'raw-name', estimate_usd: null, no_price: true, status: 'estimate_only' }),
    row({ connection: { id: 'g', name: 'Low' }, models: ['m-low'], estimate_usd: '0.25', estimate_partial: true, status: 'estimate_only' }),
    row({ connection: { id: 'h', name: 'Less' }, models: ['m-less'], estimate_usd: '5', confirmed_usd: '3', difference_usd: '-2', differs: true, status: 'differs', developer: 'alice', per_developer: [{ user: 'alice', usd: '1' }] }),
  ],
  connections: [
    connection({ id: 'a', name: 'Answers', confirmed_by: 'answers' }),
    connection({ id: 'd', name: 'Report', kind: 'openai', confirmed_by: 'uploaded_reports', covers: { first: '2026-12-01', last: '2026-12-19' }, received_at: '2026-12-20T09:30:00Z' }),
    connection({ id: 'e', name: 'Estimate', kind: 'openai_compatible' }),
  ],
}

function serve(handlers: Record<string, (call: Call) => Answer> = {}, cost: unknown = sample) {
  const calls: Call[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    if (path === '/api/auth-options') return { ok: true, status: 200, json: async () => ({ csrf_token: 't' }) }
    const call: Call = { method, path, body: init.body ? JSON.parse(String(init.body)) : undefined }
    calls.push(call)
    const answer = handlers[`${method} ${path.split('?')[0]}`]?.(call) ?? { body: cost }
    return { ok: (answer.status ?? 200) < 400, status: answer.status ?? 200, json: async () => answer.body }
  }))
  return calls
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const rowOf = (name: string) => within(screen.getByRole('region', { name: 'Cost by connection and model' })).getByRole('row', { name: new RegExp(`^${name}\\b`) })

test('COST-UI-01: the heading, the intro and the three periods are the canvas words', async () => {
  serve()
  render(<CostPage />)
  expect(screen.getByRole('heading', { name: 'Cost', level: 1 })).toBeTruthy()
  expect(screen.getByText('Every figure is an estimate until the provider confirms it. Confirmed is filled only where the provider said what it charged.')).toBeTruthy()
  const select = screen.getByLabelText('Show') as HTMLSelectElement
  expect([...select.options].map(option => option.text)).toEqual(['This month', 'Last month', 'Today'])
  expect(select.value).toBe('this_month')
  await screen.findByText('m-answers')
})

test.each([
  ['Answers', ['Answers', 'm-answers', '$2.00', '$2.00', 'None', "Confirmed by the provider's answers"]],
  ['Partial', ['Partial', 'm-partial', '$3.00', '$1.25 (4 of 9 requests)', 'Not known yet', 'Partly confirmed']],
  ['Differs', ['Differs', 'm-differs', '$10.00', '$12.00', '$2.00 more', 'Differs']],
  ['Report', ['Report', 'm-report', '$0.004', '$0.004', 'None', "Confirmed by the provider's report of 20 December 2026"]],
  ['Estimate', ['Estimate', 'm-estimate', '$0.50', 'Not confirmed', 'Not known', 'Estimate only']],
])('COST-UI-02: the %s row shows its figures and its status', async (name, cells) => {
  serve()
  render(<CostPage />)
  await screen.findByText('m-answers')
  expect(within(rowOf(name)).getAllByRole('cell').map(cell => cell.textContent)).toEqual(cells)
})

test('COST-UI-03: every status has its own mark, and no row offers Why', async () => {
  serve()
  render(<CostPage />)
  await screen.findByText('m-answers')
  expect(screen.queryByText('Why')).toBeNull()
  expect(screen.queryByRole('link', { name: /why/i })).toBeNull()
  expect(rowOf('Differs').querySelector('svg polygon')).toBeTruthy()
  expect(rowOf('Partial').querySelector('svg path')).toBeTruthy()
  expect(rowOf('Estimate').querySelector('svg circle[fill="none"]')).toBeTruthy()
  expect(rowOf('Answers').querySelector('svg circle[fill="currentColor"]')).toBeTruthy()
})

test('COST-UI-04: a model with no price, a partial estimate and a model-less row', async () => {
  serve()
  render(<CostPage />)
  await screen.findByText('m-answers')
  const unpriced = within(rowOf('Unpriced')).getAllByRole('cell').map(cell => cell.textContent)
  expect(unpriced.slice(1, 3)).toEqual(['raw-name', 'no list price'])
  expect(within(rowOf('Low')).getByText("m-low: some of its tokens couldn't be priced, so its cost may be low.")).toBeTruthy()
  expect(within(rowOf('Less')).getAllByRole('cell')[4].textContent).toBe('$2.00 less')
})

test('COST-UI-05: the footer names the price list date and the totals-only line', async () => {
  serve()
  render(<CostPage />)
  await screen.findByText('m-answers')
  expect(screen.getByText(/^Estimates use the price list of 1 December 2026\. A row differs when its two figures are more than one cent and more than 5% apart\. Totals only: nobody's own usage is shown here\.$/)).toBeTruthy()
})

test('COST-UI-06: the page shows no per-developer figure even when the answer carries one', async () => {
  serve()
  const { container } = render(<CostPage />)
  await screen.findByText('m-answers')
  expect(container.textContent).not.toMatch(/alice|developer/i)
})

test('COST-UI-07: choosing another period asks for it', async () => {
  const user = userEvent.setup()
  const calls = serve()
  render(<CostPage />)
  await screen.findByText('m-answers')
  expect(calls.at(-1)!.path).toBe('/api/cost?period=this_month')
  await user.selectOptions(screen.getByLabelText('Show'), 'Last month')
  await waitFor(() => expect(calls.at(-1)!.path).toBe('/api/cost?period=last_month'))
  await user.selectOptions(screen.getByLabelText('Show'), 'Today')
  await waitFor(() => expect(calls.at(-1)!.path).toBe('/api/cost?period=today'))
})

test('COST-UI-08: how each connection is confirmed, by answers, uploaded reports and nothing yet', async () => {
  serve()
  render(<CostPage />)
  await screen.findByText('m-answers')
  const table = screen.getByRole('region', { name: 'How each connection is confirmed' })
  const cells = (name: string) => within(within(table).getByRole('row', { name: new RegExp(`^${name}\\b`) })).getAllByRole('cell').map(cell => cell.textContent)
  expect(cells('Answers')).toEqual(['Answers', 'Each answer states its charge', 'Nothing to do', ''])
  expect(cells('Report')).toEqual(['Report', 'Uploaded reports', 'Covers 1 December 2026 to 19 December 2026', 'Upload report'])
  expect(cells('Estimate')).toEqual(['Estimate', 'Nothing yet, so its cost stays an estimate', 'No report', 'Upload report'])
  expect(within(table).queryByText(/key/i)).toBeNull()
})

test('COST-UI-09: loading, no rows and an answer that does not come', async () => {
  serve({}, { ...sample, rows: [], connections: [] })
  render(<CostPage />)
  expect(screen.getAllByText('Loading…').length).toBe(2)
  expect(await screen.findByText('No records found.')).toBeTruthy()
  expect(screen.getByText('No connections yet')).toBeTruthy()
  cleanup()
  serve({ 'GET /api/cost': () => ({ status: 500, body: {} }) })
  render(<CostPage />)
  expect((await screen.findByRole('alert')).textContent).toBe('Cost could not load. Keeplane returned 500.')
  expect(screen.getByText('Cost unavailable')).toBeTruthy()
})

test('COST-UI-10: Cost follows Models and routing in the navigation', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }))
  render(<MemoryRouter initialEntries={['/app/cost']}><Shell identity={{ id: 'u', username: 'admin', role: 'admin' }}>x</Shell></MemoryRouter>)
  const labels = screen.getAllByRole('link').map(link => link.textContent)
  expect(labels.indexOf('Cost')).toBe(labels.indexOf('Models and routing') + 1)
  expect(screen.getByRole('link', { name: 'Cost' }).getAttribute('href')).toBe('/app/cost')
  expect(screen.getByRole('link', { name: 'Cost' }).getAttribute('aria-current')).toBe('page')
})

async function openDialog(user: ReturnType<typeof userEvent.setup>, name = 'Estimate') {
  await screen.findByText('m-answers')
  await user.click(screen.getByRole('button', { name: `Upload report for ${name}` }))
  return screen.getByRole('dialog')
}
const reportFile = (text = 'day,model,cost_usd\n2026-12-01,m,1\n') => new File([text], 'report.csv', { type: 'text/csv' })

test('COST-UI-11: the dialog asks for the file and sends its text for the connection, then closes and reloads', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'POST /api/cost/reports': () => ({ body: { days: { first: '2026-12-01', last: '2026-12-01', count: 1 }, models: ['m'], rows: 1, unmatched_models: [] } }) })
  render(<CostPage />)
  const dialog = await openDialog(user)
  expect(within(dialog).getByRole('heading', { name: 'Upload report' })).toBeTruthy()
  expect(within(dialog).getByText('For Estimate. The newest figures replace older ones for the same days.')).toBeTruthy()
  expect(within(dialog).getByText("The cost report as you downloaded it from Estimate, or Keeplane's CSV: day, model, cost in US dollars.")).toBeTruthy()
  const send = within(dialog).getByRole('button', { name: 'Upload report' }) as HTMLButtonElement
  expect(send.disabled).toBe(true)
  await user.upload(within(dialog).getByLabelText('Report file'), reportFile())
  const reads = calls.filter(call => call.path.startsWith('/api/cost?')).length
  await user.click(send)
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const post = calls.find(call => call.method === 'POST')!
  expect(post.path).toBe('/api/cost/reports')
  expect(post.body).toEqual({ connection: 'e', text: 'day,model,cost_usd\n2026-12-01,m,1\n' })
  await waitFor(() => expect(calls.filter(call => call.path.startsWith('/api/cost?')).length).toBe(reads + 1))
})

test('COST-UI-12: a report that was not read shows the reason, saves nothing and changes nothing', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'POST /api/cost/reports': () => ({ status: 400, body: { error: "The report wasn't read", reason: 'Line 2: cost_usd is not a number' } }) })
  render(<CostPage />)
  const dialog = await openDialog(user)
  await user.upload(within(dialog).getByLabelText('Report file'), reportFile('nonsense'))
  await user.click(within(dialog).getByRole('button', { name: 'Upload report' }))
  const alert = await within(dialog).findByRole('alert')
  expect(alert.textContent).toBe("The report wasn't readLine 2: cost_usd is not a number. Nothing was saved. Check the details and try again.")
  expect(screen.getByRole('dialog')).toBeTruthy()
  expect(calls.filter(call => call.path.startsWith('/api/cost?')).length).toBe(1)
  expect(screen.getByRole('dialog')).toBeTruthy()
})

test('COST-UI-13: a file over 60 KiB is refused in the browser with the server\'s reason, and nothing is sent', async () => {
  const user = userEvent.setup()
  const calls = serve()
  render(<CostPage />)
  const dialog = await openDialog(user)
  await user.upload(within(dialog).getByLabelText('Report file'), reportFile('x'.repeat(60 * 1024 + 1)))
  await user.click(within(dialog).getByRole('button', { name: 'Upload report' }))
  expect((await within(dialog).findByRole('alert')).textContent).toBe("The report wasn't readThe file is too large; upload fewer days. Nothing was saved. Check the details and try again.")
  expect(calls.some(call => call.method === 'POST')).toBe(false)
})

test('COST-UI-14: a 413 from the server is shown in the same alert', async () => {
  const user = userEvent.setup()
  serve({ 'POST /api/cost/reports': () => ({ status: 413, body: { error: 'Request is too large' } }) })
  render(<CostPage />)
  const dialog = await openDialog(user)
  await user.upload(within(dialog).getByLabelText('Report file'), reportFile())
  await user.click(within(dialog).getByRole('button', { name: 'Upload report' }))
  expect((await within(dialog).findByRole('alert')).textContent).toContain('Request is too large. Nothing was saved.')
})

test('COST-UI-15: Cancel closes the dialog without sending', async () => {
  const user = userEvent.setup()
  const calls = serve()
  render(<CostPage />)
  const dialog = await openDialog(user)
  await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(calls.some(call => call.method === 'POST')).toBe(false)
})

test('COST-UI-16: the fake answers use exactly the field names the server test checks', () => {
  const names = (value: object) => Object.keys(value).sort()
  expect(names(sample)).toEqual([...fields.answer].sort())
  expect(names(sample.period)).toEqual([...fields.period].sort())
  for (const item of sample.rows.slice(0, 7)) {
    expect(names(item)).toEqual([...fields.row].sort())
    expect(names(item.connection)).toEqual([...fields.row_connection].sort())
  }
  for (const item of sample.connections) expect(names(item)).toEqual([...fields.connection].sort())
})

test('COST-UI-17: a report row with no matching model shows the provider model and a zero estimate', async () => {
  serve({}, { ...sample, rows: [row({ connection: { id: 'z', name: 'Zed' }, models: [], provider_model: 'report-only', estimate_usd: '0.00000000' })], connections: [] })
  render(<CostPage />)
  await screen.findByText('report-only')
  expect(within(rowOf('Zed')).getAllByRole('cell').map(cell => cell.textContent).slice(1, 3)).toEqual(['report-only', '$0.00'])
})

test.each([
  ['0.00000050', '$0.000001'], ['0.12345650', '$0.123457'], ['0.12345649', '$0.123456'], ['0.00000049', '$0.00'],
  ['0.00000000', '$0.00'], ['0.004', '$0.004'], ['0.5', '$0.50'], ['0.99999950', '$1.00'], ['0.995', '$0.995'], ['0.99', '$0.99'], ['1', '$1.00'],
  ['1.005', '$1.01'], ['1.00499999', '$1.00'], ['1234567.891', '$1,234,567.89'],
])('COST-UI-18: %s is shown as %s, from the digits and half up', (value, shown) => {
  expect(dollars(value)).toBe(shown)
})

test('COST-UI-19: confirmed requests fewer than the requests are shown whatever the status', async () => {
  serve({}, { ...sample, rows: [row({ connection: { id: 'p', name: 'Mixed' }, models: ['m-mixed'], estimate_usd: '10.00', confirmed_usd: '12.00', confirmed_requests: 3, requests: 8, difference_usd: '2.00', differs: true, status: 'differs' })], connections: [] })
  render(<CostPage />)
  await screen.findByText('m-mixed')
  expect(within(rowOf('Mixed')).getAllByRole('cell')[3].textContent).toBe('$12.00 (3 of 8 requests)')
})

test('COST-UI-20: a name that holds markup is shown as text', async () => {
  const name = '<img src=x onerror=alert(1)>'
  serve({}, { ...sample, rows: [row({ connection: { id: 'q', name }, models: ['m-markup'] })], connections: [connection({ id: 'q', name })] })
  const { container } = render(<CostPage />)
  await screen.findByText('m-markup')
  expect(container.querySelector('img')).toBeNull()
  expect(screen.getAllByText(name).length).toBe(2)
})

test('COST-UI-21: the size limit is exactly 61 440 bytes', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'POST /api/cost/reports': () => ({ body: { days: { first: '2026-12-01', last: '2026-12-01', count: 1 }, models: [], rows: 1, unmatched_models: [] } }) })
  render(<CostPage />)
  const dialog = await openDialog(user)
  await user.upload(within(dialog).getByLabelText('Report file'), reportFile('x'.repeat(61_441)))
  await user.click(within(dialog).getByRole('button', { name: 'Upload report' }))
  expect((await within(dialog).findByRole('alert')).textContent).toContain('The file is too large')
  expect(calls.some(call => call.method === 'POST')).toBe(false)
  await user.upload(within(dialog).getByLabelText('Report file'), reportFile('x'.repeat(61_440)))
  await user.click(within(dialog).getByRole('button', { name: 'Upload report' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(calls.filter(call => call.method === 'POST').length).toBe(1)
})

test('COST-UI-22: a file that is not UTF-8 is not sent and gets the not-a-CSV alert', async () => {
  const user = userEvent.setup()
  const calls = serve()
  render(<CostPage />)
  const dialog = await openDialog(user)
  await user.upload(within(dialog).getByLabelText('Report file'), new File([new Uint8Array([0x64, 0xff, 0xfe, 0x2c])], 'r.csv'))
  await user.click(within(dialog).getByRole('button', { name: 'Upload report' }))
  expect((await within(dialog).findByRole('alert')).textContent).toBe("The report wasn't readThe file is not a CSV Keeplane can read. Nothing was saved. Check the details and try again.")
  expect(calls.some(call => call.method === 'POST')).toBe(false)
})

test('COST-UI-23: the hint names OpenAI, Anthropic, or the connection for an OpenAI-compatible server', async () => {
  const user = userEvent.setup()
  serve({}, { ...sample, connections: [connection({ id: 'x', name: 'Mine', kind: 'openai' }), connection({ id: 'y', name: 'Theirs', kind: 'anthropic' })] })
  render(<CostPage />)
  await screen.findByText('m-answers')
  await user.click(screen.getByRole('button', { name: 'Upload report for Mine' }))
  expect(screen.getByText(/downloaded it from OpenAI, or/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await user.click(screen.getByRole('button', { name: 'Upload report for Theirs' }))
  expect(screen.getByText(/downloaded it from Anthropic, or/)).toBeTruthy()
})

test('COST-UI-24: every status and way of being confirmed the server can send is one the page shows', () => {
  expect(sample.rows.map(item => item.status).filter((value, index, all) => all.indexOf(value) === index).sort()).toEqual([...fields.statuses].sort())
  expect(sample.connections.map(item => item.confirmed_by).sort()).toEqual(['answers', 'none', 'uploaded_reports'])
  expect([...fields.connection_confirmed_by].sort()).toEqual(['answers', 'none', 'uploaded_reports'])
})

test('COST-UI-25: the price-list sentence is dropped when the answer has no date', async () => {
  serve({}, { ...sample, price_list_date: null })
  render(<CostPage />)
  await screen.findByText('m-answers')
  expect(screen.getByText(/^A row differs when/)).toBeTruthy()
  expect(screen.queryByText(/price list of/)).toBeNull()
})

test.each([[undefined], [null], [12], [''], ['abc'], ['1e-7'], ['-2'], [' ']])('COST-UI-26: %s is not a money value and is never shown', value => {
  expect(dollars(value)).toBeNull()
})

test.each([[undefined], [null], [12], [''], ['abc'], ['1e-7']])('COST-UI-27: a bad money field (%s) shows the no-figure words and the page stays', async bad => {
  const rows = [
    row({ connection: { id: 'k1', name: 'BadEstimate' }, models: ['m1'], estimate_usd: bad }),
    row({ connection: { id: 'k2', name: 'BadConfirmed' }, models: ['m2'], confirmed_usd: bad, status: 'confirmed_by_answers', confirmed_requests: 10 }),
    row({ connection: { id: 'k3', name: 'BadDifference' }, models: ['m3'], estimate_usd: '1', confirmed_usd: '2', confirmed_requests: 10, difference_usd: bad, differs: true, status: 'differs' }),
  ]
  const answer = { ...sample, rows } as { rows: Record<string, unknown>[] }
  if (bad === undefined) for (const item of answer.rows) { delete item.estimate_usd; delete item.confirmed_usd; delete item.difference_usd }
  serve({}, answer)
  const { container } = render(<CostPage />)
  await screen.findByText('m1')
  const cells = (name: string) => within(rowOf(name)).getAllByRole('cell').map(cell => cell.textContent)
  expect(cells('BadEstimate')[2]).toBe('no list price')
  expect(cells('BadConfirmed')[3]).toBe('Not confirmed')
  expect(cells('BadDifference')[4]).toBe('Not known')
  expect(container.textContent).not.toMatch(/abc|1e-7|undefined|null|NaN/)
})

test('COST-UI-28: a negative difference reads less, and a negative sign elsewhere is not a figure', async () => {
  serve({}, { ...sample, rows: [row({ connection: { id: 'n', name: 'Neg' }, models: ['mn'], estimate_usd: '-1', confirmed_usd: '3', confirmed_requests: 10, difference_usd: '-2.5', differs: true, status: 'differs' })], connections: [] })
  render(<CostPage />)
  await screen.findByText('mn')
  const cells = within(rowOf('Neg')).getAllByRole('cell').map(cell => cell.textContent)
  expect(cells[2]).toBe('no list price')
  expect(cells[4]).toBe('$2.50 less')
})
