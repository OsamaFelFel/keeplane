import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { ModelsPage } from '../../../components/admin-ui/src/features/models/ModelsPage'
import { CopiesSection } from '../../../components/admin-ui/src/features/models/CopiesSection'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const answer = (body: unknown) => ({ ok: true, status: 200, json: async () => body })

test('GCV-UI-01: each copy shows its state, what is missing and what to do', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => answer({
    applies: true,
    copies: [
      { name: 'gateway-0', state: 'up_to_date', problems: [], changes: [] },
      { name: 'gateway-1', state: 'behind', problems: [{ kind: 'store' }], changes: [] },
      { name: 'gateway-2', state: 'not_yet_shown', problems: [], changes: [{ model: 'new-model', kind: 'added', since: '2026-01-01T00:00:00Z', seconds_left: 200 }] },
    ],
    shown: [{ model: 'old-model', kind: 'changed', since: '2026-01-01T00:00:00Z' }],
    never_enrolled: ['outside-model'],
  })))
  render(<CopiesSection />)
  expect(await screen.findByText('Behind, cannot read the store.')).toBeTruthy()
  expect(screen.getByText(/Developers are refused on this copy/)).toBeTruthy()
  expect(screen.getByText(/new-model was added.*normal for up to 4 more minutes/)).toBeTruthy()
  expect(screen.getByText(/Every copy has shown: old-model/)).toBeTruthy()
  expect(screen.getByText(/Never enrolled.*outside-model/)).toBeTruthy()
})

test('GCV-UI-02: the view is not read or shown where the models answer does not offer it', async () => {
  const request = vi.fn(async (path: string) => answer(path === '/api/models' ? { models: [] } : { enabled: false, classes: [] }))
  vi.stubGlobal('fetch', request)
  render(<ModelsPage />)
  await screen.findByText('No models added yet')
  expect(screen.queryByRole('heading', { name: 'Gateway copies' })).toBeNull()
  expect(request.mock.calls.map(call => call[0])).not.toContain('/api/gateway-copies')
})
