import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ModelsPage } from '../../../components/admin-ui/src/features/models/ModelsPage'

const unconfirmed = {
  title: 'ergo was saved, not yet confirmed',
  detail: 'Copy gateway-1 has not shown this change. Still to be shown: the model. Developers are refused on a copy until it shows the change.',
}
const connections = [{ id: 'c1', name: 'Team server', kind: 'openai_compatible', base_url: 'https://team.example/v1', has_key: true, models: ['ergo'] }]

function serve(answers: Record<string, { status?: number; body: unknown }>) {
  vi.stubGlobal('fetch', vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    if (path === '/api/auth-options') return { ok: true, status: 200, json: async () => ({ csrf_token: 't' }) }
    const answer = answers[`${method} ${path}`]
    if (answer) return { ok: (answer.status ?? 200) < 400, status: answer.status ?? 200, json: async () => answer.body }
    const body = path === '/api/models' ? { models: [{ id: 'ergo', provider: 'custom', kind: 'local', approved: true, key_choice: 'none', owned_by_keeplane: true }] }
      : path === '/api/connections' ? { connections } : { enabled: false, classes: [] }
    return { ok: true, status: 200, json: async () => body }
  }))
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

test('CL-UI-01: a saved change a copy has not shown names the copy in a dialog', async () => {
  const user = userEvent.setup()
  serve({ 'POST /api/models/ergo/setup': { body: { unconfirmed } } })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Save' }))
  const dialog = await screen.findByRole('dialog', { name: 'ergo was saved, not yet confirmed' })
  expect(within(dialog).getByText(/Copy gateway-1 has not shown this change\./)).toBeTruthy()
  expect(screen.queryByText('Saved ergo.')).toBeNull()
  await user.click(within(dialog).getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('CL-UI-02: a saved connection change says the same', async () => {
  const user = userEvent.setup()
  serve({ 'PATCH /api/connections/c1': { body: { unconfirmed } } })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Replace key of Team server' }))
  const form = await screen.findByRole('dialog')
  await user.type(within(form).getByLabelText('New key'), 'synthetic-replacement-key')
  await user.click(within(form).getByRole('button', { name: /Save|Replace/ }))
  expect(await screen.findByRole('dialog', { name: 'ergo was saved, not yet confirmed' })).toBeTruthy()
  expect(screen.queryByText('Saved the key of Team server.')).toBeNull()
})

test('CL-UI-03: a removal a copy has not shown names the copy in its dialog', async () => {
  const user = userEvent.setup()
  const error = "Developers can't use it, but Copy gateway-1 has not shown this change. It still has the model loaded. Check the gateway."
  serve({ 'DELETE /api/models/ergo/setup': { status: 503, body: { title: 'ergo was removed', error } } })
  render(<ModelsPage />)
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Remove model' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Remove model' }))
  // Both dialogs still open show the reason.
  expect((await screen.findAllByText(error)).length).toBeGreaterThan(0)
})
