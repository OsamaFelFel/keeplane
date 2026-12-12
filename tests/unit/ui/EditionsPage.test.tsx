import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { EditionsPage } from '../../../components/admin-ui/src/features/editions/EditionsPage'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const response = (body: object, status = 200) => ({ ok: status < 400, status, json: async () => body })

function fixture(extensions: () => object) {
  const request = vi.fn(async (path: string) => {
    if (path === '/api/edition-note') return response({ enabled: true })
    if (path === '/api/installed-extensions') return extensions()
    return response({}, 404)
  })
  vi.stubGlobal('fetch', request)
  return request
}

test('EDN-UI-01: with no extension installed the card is not shown', async () => {
  const request = fixture(() => response({ server_apps: [] }))
  render(<EditionsPage />)
  await waitFor(() => expect(request).toHaveBeenCalledWith('/api/installed-extensions', expect.anything()))
  await screen.findByRole('switch')
  expect(screen.queryByRole('heading', { name: 'Installed extensions' })).toBeNull()
})

test('EDN-UI-02: an installed server app is listed with its label and path', async () => {
  fixture(() => response({ server_apps: [{ label: 'sample_ext_app', path: '/api/ext/sample_ext_app/' }] }))
  render(<EditionsPage />)
  expect(await screen.findByRole('heading', { name: 'Installed extensions' })).toBeTruthy()
  const items = screen.getAllByRole('listitem').filter(item => item.textContent?.includes('sample_ext_app'))
  expect(items).toHaveLength(1)
  expect(items[0].textContent).toContain('/api/ext/sample_ext_app/')
})

test('EDN-UI-03: a failed request hides the card and the page still works', async () => {
  fixture(() => response({ error: 'Admin access required' }, 403))
  render(<EditionsPage />)
  await screen.findByRole('switch')
  expect(screen.queryByRole('heading', { name: 'Installed extensions' })).toBeNull()
  expect(screen.getByRole('heading', { name: 'Open Source includes' })).toBeTruthy()
  expect(screen.queryByRole('alert')).toBeNull()
})
