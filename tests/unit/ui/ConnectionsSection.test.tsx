import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ModelsPage } from '../../../components/admin-ui/src/features/models/ModelsPage'

type Call = { method: string; path: string; body?: Record<string, unknown>; type?: string | null; action?: string | null }

const connections = [
  { id: 'c1', name: 'OpenRouter', kind: 'openai_compatible', base_url: 'https://openrouter.ai/api/v1', has_key: true, models: ['ergo'] },
  { id: 'c2', name: 'Spare', kind: 'openai_compatible', base_url: 'https://spare.example/v1', has_key: false, models: [] },
]

function serve(overrides: Record<string, (call: Call) => { status?: number; body: unknown }> = {}) {
  const calls: Call[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    const sent = new Headers(init.headers)
    const call: Call = { method, path, body: init.body ? JSON.parse(String(init.body)) : undefined, type: sent.get('Content-Type'), action: sent.get('X-Keeplane-Action') }
    if (path === '/api/auth-options') return { ok: true, status: 200, json: async () => ({ csrf_token: 't' }) }
    calls.push(call)
    const answer = overrides[`${method} ${path}`]?.(call)
    if (answer) return { ok: (answer.status ?? 200) < 400, status: answer.status ?? 200, json: async () => answer.body }
    const body = path === '/api/models' ? { models: [{ id: 'ergo', provider: 'OpenRouter', kind: 'cloud', approved: true, key_choice: 'shared', connection: { id: 'c1', name: 'OpenRouter', kind: 'openai_compatible' } }] }
      : path === '/api/connections' ? { connections } : { enabled: false, classes: [] }
    return { ok: true, status: 200, json: async () => body }
  }))
  return calls
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

test('CONN-UI-01: connections list their name, kind, address, key and models, and never a key', async () => {
  serve()
  render(<ModelsPage />)
  const row = await screen.findByRole('row', { name: /OpenRouter.*Has a key/ })
  expect(within(row).getByText('https://openrouter.ai/api/v1')).toBeTruthy()
  expect(within(row).getByText('ergo')).toBeTruthy()
  expect(within(screen.getByRole('row', { name: /Spare/ })).getByText('No key')).toBeTruthy()
})

test('CONN-UI-02: a connection that models use cannot be removed, and says why', async () => {
  serve()
  render(<ModelsPage />)
  const remove = await screen.findByRole('button', { name: 'Remove OpenRouter' })
  expect((remove as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByText(/1 model uses this connection \(ergo\)\. Remove it first\./)).toBeTruthy()
  expect((screen.getByRole('button', { name: 'Remove Spare' }) as HTMLButtonElement).disabled).toBe(false)
})

test('CONN-UI-03: adding a connection sends the key once from a password field and clears it', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'POST /api/connections': () => ({ status: 201, body: { id: 'c3' } }) })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Add connection' }))
  const dialog = await screen.findByRole('dialog')
  await user.type(within(dialog).getByLabelText('Name'), 'Mine')
  await user.type(within(dialog).getByLabelText('Address'), 'https://example.test/v1')
  const key = within(dialog).getByLabelText('Key (optional)') as HTMLInputElement
  expect(key.type).toBe('password')
  await user.type(key, 'sk-secret-value-123')
  await user.click(within(dialog).getByRole('button', { name: 'Add connection' }))
  expect(await screen.findByText('Added Mine.')).toBeTruthy()
  const post = calls.find(call => call.method === 'POST' && call.path === '/api/connections')
  expect(post?.body).toEqual({ name: 'Mine', kind: 'openai_compatible', base_url: 'https://example.test/v1', key: 'sk-secret-value-123' })
  expect(document.body.innerHTML).not.toContain('sk-secret-value-123')
})

test('CONN-UI-04: a refused add keeps the dialog open, clears the key and does not echo it', async () => {
  const user = userEvent.setup()
  serve({ 'POST /api/connections': () => ({ status: 400, body: { error: 'A connection with a key must use an https:// address' } }) })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Add connection' }))
  const dialog = await screen.findByRole('dialog')
  await user.type(within(dialog).getByLabelText('Name'), 'Mine')
  await user.type(within(dialog).getByLabelText('Address'), 'https://example.test')
  await user.type(within(dialog).getByLabelText('Key (optional)'), 'sk-secret-value-123')
  await user.click(within(dialog).getByRole('button', { name: 'Add connection' }))
  expect(await within(dialog).findByText('A connection with a key must use an https:// address')).toBeTruthy()
  expect((within(dialog).getByLabelText('Key (optional)') as HTMLInputElement).value).toBe('')
  expect(document.body.innerHTML).not.toContain('sk-secret-value-123')
})

test('CONN-UI-05: changing the address of a keyed connection asks for the key again and sends both', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'PATCH /api/connections/c1': () => ({ body: {} }) })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Change address of OpenRouter' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText(/enter the key again below/)).toBeTruthy()
  const address = within(dialog).getByLabelText('Address')
  await user.clear(address); await user.type(address, 'https://new.example/v1')
  await user.type(within(dialog).getByLabelText('Key, entered again'), 'sk-secret-value-123')
  await user.click(within(dialog).getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Changed the address of OpenRouter.')).toBeTruthy()
  expect(calls.find(call => call.method === 'PATCH')?.body).toEqual({ base_url: 'https://new.example/v1', key: 'sk-secret-value-123' })
})

test('CONN-UI-06: a keyless connection changes its address without a key field', async () => {
  const user = userEvent.setup()
  serve()
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Change address of Spare' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).queryByLabelText(/Key/)).toBeNull()
})

test('CONN-UI-07: replacing a key on a connection with no models asks for a model to test it on', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'PATCH /api/connections/c2': () => ({ body: {} }) })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Add key of Spare' }))
  const dialog = await screen.findByRole('dialog')
  await user.type(within(dialog).getByLabelText('New key'), 'sk-secret-value-123')
  await user.type(within(dialog).getByLabelText('Model to test the key on'), 'vendor/model-1')
  await user.click(within(dialog).getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved the key of Spare.')
  expect(calls.find(call => call.method === 'PATCH')?.body).toEqual({ key: 'sk-secret-value-123', test_model: 'vendor/model-1' })
})

test('CONN-UI-08: adding a model on a connection sends the provider model name and rates', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'POST /api/models': () => ({ body: {} }) })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Add model' }))
  const dialog = await screen.findByRole('dialog')
  await user.selectOptions(within(dialog).getByLabelText('Provider'), 'connection')
  await user.selectOptions(within(dialog).getByLabelText('Connection'), 'c1')
  await user.type(within(dialog).getByLabelText('Model id in Keeplane'), 'ergo-2')
  await user.type(within(dialog).getByLabelText("Provider's model name"), 'amazon/ergo-2.0')
  await user.type(within(dialog).getByLabelText('Input'), '1.5')
  await user.type(within(dialog).getByLabelText('Output'), '6')
  await user.type(within(dialog).getByLabelText('Date copied'), '2026-05-01')
  await user.type(within(dialog).getByLabelText('Source'), 'provider price page')
  await user.click(within(dialog).getByRole('button', { name: 'Add model' }))
  await screen.findByText('Added ergo-2.')
  expect(calls.find(call => call.method === 'POST' && call.path === '/api/models')?.body).toEqual({
    name: 'ergo-2', model: 'amazon/ergo-2.0', connection: 'c1',
    rates: { input: '1.5', output: '6', date: '2026-05-01', source: 'provider price page' },
  })
})

test('CONN-UI-09: a keyed connection with no models asks for a test model when its address changes', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'PATCH /api/connections/c1': () => ({ body: {} }) })
  const original = connections[0].models
  connections[0].models = []
  try {
    render(<ModelsPage />)
    await user.click(await screen.findByRole('button', { name: 'Change address of OpenRouter' }))
    const dialog = await screen.findByRole('dialog')
    const address = within(dialog).getByLabelText('Address')
    await user.clear(address); await user.type(address, 'https://new.example/v1')
    await user.type(within(dialog).getByLabelText('Key, entered again'), 'sk-secret-value-123')
    await user.type(within(dialog).getByLabelText('Model to test the key on'), 'vendor/model-1')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    await screen.findByText('Changed the address of OpenRouter.')
    expect(calls.find(call => call.method === 'PATCH')?.body).toEqual({ base_url: 'https://new.example/v1', key: 'sk-secret-value-123', test_model: 'vendor/model-1' })
  } finally { connections[0].models = original }
})

test('CONN-UI-10: when the connections cannot load, the section says so instead of "No connections yet"', async () => {
  serve({ 'GET /api/connections': () => ({ status: 500, body: { error: 'Boom' } }) })
  render(<ModelsPage />)
  expect(await screen.findByText(/Provider connections could not load\. Boom/)).toBeTruthy()
  expect(screen.queryByText('No connections yet')).toBeNull()
})

test('CONN-UI-11: a failed remove reloads the list', async () => {
  const user = userEvent.setup()
  const calls = serve({ 'DELETE /api/connections/c2': () => ({ status: 503, body: { error: 'Connection removed, but its key file needs cleanup' } }) })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Remove Spare' }))
  const dialog = await screen.findByRole('dialog')
  const before = calls.filter(call => call.path === '/api/connections' && call.method === 'GET').length
  await user.click(within(dialog).getByRole('button', { name: 'Remove connection' }))
  expect(await within(dialog).findByText(/key file needs cleanup/)).toBeTruthy()
  await vi.waitFor(() => expect(calls.filter(call => call.path === '/api/connections' && call.method === 'GET').length).toBeGreaterThan(before))
})

test('CONN-UI-12: removing a connection sends JSON with the action header and says it was removed', async () => {
  const user = userEvent.setup()
  const calls = serve()
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Remove Spare' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Remove connection' }))
  expect(await screen.findByText('Removed Spare.')).toBeTruthy()
  expect(calls.filter(call => call.method === 'DELETE')).toEqual([{ method: 'DELETE', path: '/api/connections/c2', body: {}, type: 'application/json', action: '1' }])
})
