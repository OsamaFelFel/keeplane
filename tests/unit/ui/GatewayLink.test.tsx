import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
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

test('GL-UI-04: a link not turned on says where it can be', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => answer({
    applies: true, state: 'off', encrypted: false, plain_port: 'open', off_reason: 'not_set_up', problems: [],
  })))
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText('Not encrypted: TLS is not turned on for this connection.')).toBeTruthy()
  expect(screen.getByText('The Docker preview turns it on when you run up.py. On Kubernetes, set the chart values gatewayLink.certificateSecret and gatewayLink.ca, then gatewayLink.gatewayCalls; see the certificate operations guide.')).toBeTruthy()
  expect(screen.queryByText(/certificate operations guide in the documentation/)).toBeNull()
})

test('GL-UI-05: one copy that cannot be read is not said to be an install with no model', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => answer({
    applies: true, state: 'unknown', encrypted: null, plain_port: 'open', problems: [],
    copies: [{ name: 'gateway-0', calls: 'tls' }, { name: 'gateway-1', calls: 'unknown' }],
  })))
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText('Not known: not every gateway copy shows how it calls Keeplane.')).toBeTruthy()
  expect(screen.queryByText(/no model is set up/)).toBeNull()
})

test('GL-UI-06: Check connection asks anew, and the view says when it was read', async () => {
  const request = vi.fn(async (_path: string) => answer({
    applies: true, state: 'ok', encrypted: true, plain_port: 'open', problems: [], read_at: '2026-12-24T10:00:00Z',
  }))
  vi.stubGlobal('fetch', request)
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText(/^Read at /)).toBeTruthy()
  fireEvent.click(await screen.findByRole('button', { name: 'Check connection' }))
  await vi.waitFor(() => expect(request.mock.calls.map(call => call[0])).toEqual(['/api/gateway-link', '/api/gateway-link?fresh=1']))
})

test('GL-UI-07: a gateway left on TLS with no listener is shown as an error with the repair', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => answer({
    applies: true, state: 'error', encrypted: false, plain_port: 'open', off_reason: 'app_not_listening', problems: ['listener_off'],
  })))
  render(<LinkSection customerRun={false} />)
  expect((await screen.findByRole('alert')).textContent).toContain('A gateway copy calls Keeplane over TLS, but Keeplane has no TLS listener. The gateway\'s checks are refused until this is repaired. On the Docker preview, run up.py again.')
  expect(screen.getByText("Not encrypted: Keeplane's own TLS listener is off.")).toBeTruthy()
})

test('GL-UI-08: while a first read runs, the view asks again by itself', async () => {
  const request = vi.fn()
    .mockImplementationOnce(async () => answer({ applies: true, state: 'reading' }))
    .mockImplementation(async () => answer({ applies: true, state: 'ok', encrypted: true, plain_port: 'open', problems: [] }))
  vi.stubGlobal('fetch', request)
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText(/Keeplane is reading the connection/)).toBeTruthy()
  expect(await screen.findByText('Encrypted: the gateway calls Keeplane over TLS.', {}, { timeout: 4000 })).toBeTruthy()
})

test('GL-UI-09: port 3000 is shown closed, or not known', async () => {
  const report = { applies: true, state: 'ok', encrypted: true, problems: [] }
  const request = vi.fn()
    .mockImplementationOnce(async () => answer({ ...report, plain_port: 'closed' }))
    .mockImplementation(async () => answer({ ...report, plain_port: 'unknown' }))
  vi.stubGlobal('fetch', request)
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText('Port 3000 is closed to the gateway.')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Check connection' }))
  expect(await screen.findByText('Not known: port 3000 did not answer the check.')).toBeTruthy()
})

test('GL-UI-10: why request records are off is shown only when the answer says so', async () => {
  const report = { applies: true, state: 'ok', encrypted: true, plain_port: 'open', problems: [] }
  const reason = 'Request records are off: port 3000 is still open to the gateway.'
  const request = vi.fn()
    .mockImplementationOnce(async () => answer({ ...report, records_off: reason }))
    .mockImplementation(async () => answer(report))
  vi.stubGlobal('fetch', request)
  render(<LinkSection customerRun={false} />)
  expect(await screen.findByText(reason)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Check connection' }))
  await vi.waitFor(() => expect(screen.queryByText(/records/i)).toBeNull())
})
