import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { ModelsPage } from '../../../components/admin-ui/src/features/models/ModelsPage'
import { LinkSection } from '../../../components/admin-ui/src/features/models/LinkSection'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const answer = (body: unknown) => ({ ok: true, status: 200, json: async () => body })
const dates = (status: string, days: number) => ({ expires: '2027-01-01T00:00:00Z', days_left: days, status })

test('GL-UI-01: an encrypted link with the plain port open shows both dates and no warning', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => answer({
    applies: true, state: 'ok', encrypted: true, plain_port: 'open',
    app_certificate: dates('valid', 300), authority: dates('valid', 3000), problems: [],
    copies: [{ name: 'gateway-0', calls: 'tls' }, { name: 'gateway-1', calls: 'plain' }],
  })))
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText(/^Encrypted:/)).toBeTruthy()
  expect(screen.getByText('Port 3000 is still open to the gateway.')).toBeTruthy()
  expect(screen.getByText('gateway-0 calls Keeplane over TLS.')).toBeTruthy()
  expect(screen.getByText('gateway-1 calls Keeplane over plain HTTP.')).toBeTruthy()
  expect(screen.getByText(/The app's certificate expires on/)).toBeTruthy()
  expect(screen.getByText(/The certificate authority expires on/)).toBeTruthy()
  expect(screen.queryByRole('alert')).toBeNull()
})

test('GL-UI-02: a warning, an error and a link left off say so', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => answer({
    applies: true, state: 'error', encrypted: true, plain_port: 'open',
    app_certificate: dates('expires soon', 1), authority: dates('expired', -1),
    problems: ['authority_expired'],
  })))
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText(/1 day left; replace it now/)).toBeTruthy()
  expect(screen.getByText(/The certificate authority expired on/)).toBeTruthy()
  expect(screen.getByRole('alert').textContent).toMatch(/still accepts it/)
  cleanup()
  vi.stubGlobal('fetch', vi.fn(async () => answer({
    applies: true, state: 'off', encrypted: false, plain_port: 'open', off_reason: 'certificates', problems: [],
  })))
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText("Not encrypted: the installer could not make or check the link's certificates.")).toBeTruthy()
})

test('GL-UI-03: a gateway you run is told it does not apply, and nothing is read', async () => {
  const request = vi.fn(async (path: string) => answer(path === '/api/models' ? { models: [], customer_run_gateway: true } : { enabled: false, classes: [] }))
  vi.stubGlobal('fetch', request)
  render(<ModelsPage />)
  expect(await screen.findByText('Does not apply: you run the gateway yourself.')).toBeTruthy()
  expect(request.mock.calls.map(call => call[0])).not.toContain('/api/gateway-link')
})
