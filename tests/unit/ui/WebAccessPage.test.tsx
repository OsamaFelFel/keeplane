import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { WebAccessPage } from '../../../components/admin-ui/src/features/web-access/WebAccessPage'

type Call = { method: string; path: string; body?: Record<string, unknown>; type?: string | null; action?: string | null }

const entry = (id: number, label: string, internal = false) => ({ id, host: label, wildcard: label.startsWith('*.'), path_prefix: '', internal, label, created_by: 'admin', created_at: '2026-05-01T00:00:00Z' })

function serve(list = [entry(1, 'docs.python.org')], rows: unknown[] = [], count = rows.length) {
  const calls: Call[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    if (path === '/api/auth-options') return { ok: true, status: 200, json: async () => ({ csrf_token: 't' }) }
    const sent = new Headers(init.headers)
    calls.push({ method, path, body: init.body ? JSON.parse(String(init.body)) : undefined, type: sent.get('Content-Type'), action: sent.get('X-Keeplane-Action') })
    const body = path.startsWith('/api/web/destinations') ? (method === 'GET' ? { destinations: list } : {})
      : { count, page: 1, page_size: 25, results: rows }
    return { ok: true, status: 200, json: async () => body }
  }))
  return calls
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

test('WEB-UI-01: an empty list says web access is off', async () => {
  serve([])
  render(<WebAccessPage />)
  expect(await screen.findByText('No destinations approved. Web access is off.')).toBeTruthy()
  expect(screen.getByText(/An empty list means web access is off/)).toBeTruthy()
})

test('WEB-UI-02: the internal mark is off for a *. entry and not sent', async () => {
  const user = userEvent.setup()
  const calls = serve()
  render(<WebAccessPage />)
  await screen.findByText('docs.python.org')
  const mark = screen.getByLabelText('Internal host') as HTMLInputElement
  expect(mark.disabled).toBe(false)
  await user.type(screen.getByLabelText('Host'), '*.python.org')
  expect(mark.disabled).toBe(true)
  expect(screen.getByText('Only an exact host can be marked internal, not a *. entry.')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Approve destination' }))
  await screen.findByText('Approved *.python.org.')
  expect(calls.find(call => call.method === 'POST')?.body).toEqual({ host: '*.python.org', internal: false })
})

test('WEB-UI-03: an exact host with a path prefix and the internal mark is sent as typed', async () => {
  const user = userEvent.setup()
  const calls = serve()
  render(<WebAccessPage />)
  await screen.findByText('docs.python.org')
  await user.type(screen.getByLabelText('Host'), 'wiki.corp.example')
  await user.type(screen.getByLabelText('Path prefix (optional)'), '/docs/')
  await user.click(screen.getByLabelText('Internal host'))
  await user.click(screen.getByRole('button', { name: 'Approve destination' }))
  await screen.findByText(/Approved wiki.corp.example/)
  expect(calls.find(call => call.method === 'POST')?.body).toEqual({ host: 'wiki.corp.example', path_prefix: '/docs/', internal: true })
})

test('WEB-UI-04: removing a destination asks first, then deletes it', async () => {
  const user = userEvent.setup()
  const calls = serve()
  render(<WebAccessPage />)
  await user.click(await screen.findByRole('button', { name: 'Remove docs.python.org' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText(/It is the last one, so web access turns off/)).toBeTruthy()
  await user.click(within(dialog).getByRole('button', { name: 'Remove destination' }))
  await screen.findByText('Removed docs.python.org.')
  expect(calls.filter(call => call.method === 'DELETE')).toEqual([{ method: 'DELETE', path: '/api/web/destinations/1', body: {}, type: 'application/json', action: '1' }])
})

test('WEB-UI-05: the log shows each request and filters by since, project and user', async () => {
  const user = userEvent.setup()
  const row = { id: 1, at: '2026-05-02T10:00:00Z', user_id: 'u1', username: 'ada', project_id: 'p-1', url: 'https://docs.python.org/3/', allowed: false, reason: 'not approved', status: null, bytes: null }
  const calls = serve([], [row], 60)
  render(<WebAccessPage />)
  const line = await screen.findByRole('row', { name: /ada/ })
  expect(within(line).getByText('not approved')).toBeTruthy()
  expect(within(line).getByText('https://docs.python.org/3/')).toBeTruthy()
  expect(screen.getByText(/60 requests · page 1 of 3/)).toBeTruthy()
  await user.type(screen.getByLabelText('Since'), '2026-05-01')
  await user.type(screen.getByLabelText('Project'), 'p-1')
  await user.type(screen.getByLabelText('User'), 'ada')
  await user.click(screen.getByRole('button', { name: 'Filter' }))
  await screen.findByRole('row', { name: /ada/ })
  const last = calls.filter(call => call.path.startsWith('/api/web/requests')).at(-1)!
  const query = new URLSearchParams(last.path.split('?')[1])
  expect(Object.fromEntries(query)).toEqual({ page: '1', page_size: '25', since: '2026-05-01', project: 'p-1', user: 'ada' })
})

test('WEB-UI-06: Next asks the server for the next page', async () => {
  const user = userEvent.setup()
  const calls = serve([], [], 60)
  render(<WebAccessPage />)
  await user.click(await screen.findByRole('button', { name: 'Next' }))
  await vi.waitFor(() => expect(calls.some(call => call.path.includes('page=2'))).toBe(true))
})
