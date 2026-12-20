// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import '@/i18n'
import { HealthStatus } from './HealthStatus'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function renderWithResponse(status: number) {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ status: 'ok' }, { status })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <HealthStatus />
    </QueryClientProvider>,
  )
}

test('affiche le serveur disponible', async () => {
  renderWithResponse(200)
  expect(await screen.findByText('Serveur disponible')).toBeTruthy()
})

test('propose de réessayer quand le serveur échoue', async () => {
  renderWithResponse(503)
  expect(await screen.findByRole('button', { name: 'Réessayer' })).toBeTruthy()
})
