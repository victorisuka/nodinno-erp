// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import App from './App'
import './i18n'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

type Reply = [status: number, body: unknown]

function open(path: string, replies: Record<string, Reply>) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const [status, body] = replies[`${init?.method ?? 'GET'} ${url}`] ?? [204, null]
    return status === 204 ? new Response(null, { status }) : Response.json(body, { status })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function submitLogin() {
  fireEvent.change(screen.getByLabelText('Adresse e-mail'), { target: { value: 'a@b.test' } })
  fireEvent.change(screen.getByLabelText('Mot de passe'), { target: { value: 'secret-de-test' } })
  fireEvent.click(screen.getByRole('button', { name: 'Se connecter' }))
}

const me = {
  id: '1',
  email: null,
  first_name: 'Jean',
  last_name: 'Martin',
  language: 'fr',
  mfa_enabled: false,
  must_change_password: false,
  organisations: [
    { organisation_id: 'a', organisation_name: 'Groupe A' },
    { organisation_id: 'b', organisation_name: 'Groupe B' },
  ],
}

test('sans session, renvoie à la connexion', async () => {
  open('/', { 'GET /api/v1/me': [403, { code: 'NON_AUTHENTIFIE' }] })
  expect(await screen.findByRole('button', { name: 'Se connecter' })).toBeTruthy()
})

test('demande le second facteur quand le serveur l’exige', async () => {
  open('/connexion', { 'POST /api/v1/auth/login': [200, { status: 'mfa_required' }] })
  submitLogin()
  expect(await screen.findByLabelText('Code à 6 chiffres ou code de secours')).toBeTruthy()
})

test('affiche le message d’erreur du serveur', async () => {
  open('/connexion', { 'POST /api/v1/auth/login': [400, { code: 'X', message: 'Refusé.' }] })
  submitLogin()
  expect((await screen.findByRole('alert')).textContent).toBe('Refusé.')
})

test('impose le changement du mot de passe provisoire', async () => {
  open('/profil', { 'GET /api/v1/me': [200, { ...me, must_change_password: true }] })
  expect(await screen.findByText('Changez votre mot de passe')).toBeTruthy()
  expect(screen.queryByText('Identité')).toBeNull()
})

test('fait choisir l’organisation quand il y en a plusieurs', async () => {
  open('/', { 'GET /api/v1/me': [200, me] })
  fireEvent.click(await screen.findByRole('button', { name: 'Groupe B' }))
  expect(await screen.findByRole('heading', { name: 'Groupe B' })).toBeTruthy()
})

const solo = { ...me, organisations: [me.organisations[0]] }
const context = (...permissions: string[]) => ({ membership_id: 'm1', permissions })

test('ne propose que les écrans permis', async () => {
  open('/', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context('user.view')],
  })
  expect(await screen.findByRole('link', { name: 'Utilisateurs' })).toBeTruthy()
  expect(screen.queryByRole('link', { name: 'Rôles' })).toBeNull()
})

test('signale qu’il faut activer la double authentification', async () => {
  open('/', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [403, { code: 'MFA_REQUISE', message: 'x' }],
  })
  expect((await screen.findByRole('alert')).textContent).toContain('double authentification')
})

test('liste les utilisateurs sans proposer la création si elle est interdite', async () => {
  const user = {
    id: 'u1',
    first_name: 'Ana',
    last_name: 'K',
    email: null,
    local_username: 'ana',
    job_title: '',
    status: 'active',
  }
  open('/utilisateurs', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context('user.view')],
    'GET /api/v1/users?search=&page=1': [200, { count: 1, next: null, results: [user] }],
  })
  expect(await screen.findByRole('link', { name: 'Ana K' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Nouvel utilisateur' })).toBeNull()
})
