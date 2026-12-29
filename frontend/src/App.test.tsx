// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { queryDefaults } from './api/queries'
import App from './App'
import { useActiveEstablishment } from './features/account/store'
import { useOffline } from './features/pos/offline/store'
import './i18n'

afterEach(() => {
  // Le contexte actif vit dans un store propre à l'onglet : on le vide entre deux tests.
  useActiveEstablishment.setState({ byOrganisation: {} })
  cleanup()
  vi.unstubAllGlobals()
})

type Reply = [status: number, body: unknown]

function open(path: string, replies: Record<string, Reply>) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    // Une réponse peut dépendre de l'établissement actif : « GET url @id ».
    const key = `${init?.method ?? 'GET'} ${url}`
    const place = (init?.headers as Record<string, string> | undefined)?.['X-Establishment-Id']
    const [status, body] = replies[`${key} @${place}`] ?? replies[key] ?? [204, null]
    return status === 204 ? new Response(null, { status }) : Response.json(body, { status })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { ...queryDefaults, queries: { ...queryDefaults.queries, retry: false } } })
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
const menu = (module: string, ...items: [string, string][]) => ({
  module,
  items: items.map(([label, route]) => ({ label, route })),
})
const context = (...permissions: string[]) => ({
  membership_id: 'm1',
  permissions,
  establishments: [{ id: 'e1', code: 'KIN', name: 'Hôtel Kinshasa', type: 'hotel', status: 'actif' }],
  menus: permissions.includes('user.view')
    ? [menu('core', ['menu.users', '/utilisateurs'])]
    : [],
  establishment: null,
})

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

test('le choix d’un établissement fait paraître les menus de ses modules', async () => {
  const here = {
    ...context('user.view'),
    menus: [menu('core', ['menu.users', '/utilisateurs']), menu('pms', ['menu.pms.rooms', '/chambres'])],
    establishment: { id: 'e1', permissions: ['room.view'], modules: { pms: 'actif' } },
  }
  open('/', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context('user.view')],
    'GET /api/v1/me/context @e1': [200, here],
  })
  const select = await screen.findByLabelText('Établissement actif')
  expect(screen.queryByRole('link', { name: 'Chambres' })).toBeNull()
  fireEvent.change(select, { target: { value: 'e1' } })
  expect(await screen.findByRole('link', { name: 'Chambres' })).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Hébergement' })).toBeTruthy()
})

test('un module inactif affiche le refus du serveur', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: [], modules: { pms: 'inactif' } },
  }
  open('/types-chambres', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/pms/room-types @e1': [403, { code: 'MODULE_INACTIF', message: 'Module inactif.' }],
    'GET /api/v1/pms/amenities @e1': [403, { code: 'MODULE_INACTIF', message: 'Module inactif.' }],
  })
  expect(await screen.findByText(/Choisissez d'abord un établissement/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Établissement actif'), { target: { value: 'e1' } })
  expect((await screen.findByRole('alert')).textContent).toBe('Module inactif.')
})

class FakeSocket {
  static last: FakeSocket | null = null
  url: string
  onopen: (() => void) | null = null
  onmessage: ((message: { data: string }) => void) | null = null
  onclose: ((closing: { code: number }) => void) | null = null
  constructor(url: string) {
    this.url = url
    FakeSocket.last = this
  }
  close() {}
}

test('un changement de droit annoncé en direct met l’écran à jour sans recharger', async () => {
  vi.stubGlobal('WebSocket', FakeSocket)
  const replies: Record<string, Reply> = {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
  }
  open('/', replies)
  await screen.findByLabelText('Établissement actif')
  expect(screen.queryByRole('link', { name: 'Utilisateurs' })).toBeNull()
  expect(FakeSocket.last?.url).toContain('/ws/v1/events?organisation=a')
  replies['GET /api/v1/me/context'] = [200, context('user.view')]
  FakeSocket.last?.onmessage?.({ data: JSON.stringify({ type: 'permissions.changed' }) })
  expect(await screen.findByRole('link', { name: 'Utilisateurs' })).toBeTruthy()
})

test('un accès retiré en direct ramène à l’accueil', async () => {
  vi.stubGlobal('WebSocket', FakeSocket)
  open('/utilisateurs', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context('user.view')],
    'GET /api/v1/users?search=&page=1': [200, { count: 0, next: null, results: [] }],
  })
  await screen.findByText('Aucun utilisateur.')
  FakeSocket.last?.onclose?.({ code: 4403 })
  expect(await screen.findByRole('heading', { name: 'Groupe A' })).toBeTruthy()
})

test('une intervention de l’équipe Nodinno reste signalée par un bandeau', async () => {
  const support = { level: 'lecture', ends_at: '2026-12-20T18:00:00Z' }
  open('/', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, { ...context('user.view'), membership_id: null, support }],
  })
  expect((await screen.findByText(/Intervention de l'équipe Nodinno en cours/)).textContent).toContain(
    'Lecture seule',
  )
})

test('la console est fermée à qui n’est pas du personnel Nodinno', async () => {
  open('/console', {
    'GET /api/v1/me': [200, { ...solo, is_platform_staff: false }],
    'GET /api/v1/me/context': [200, context()],
  })
  expect(await screen.findByRole('heading', { name: 'Groupe A' })).toBeTruthy()
  expect(screen.queryByText('Console Nodinno')).toBeNull()
})

test('l’activation de la double authentification affiche un QR code', async () => {
  const uri = 'otpauth://totp/Nodinno%20ERP:Jean?secret=JBSWY3DPEHPK3PXP&issuer=Nodinno%20ERP'
  open('/profil', {
    'GET /api/v1/me': [200, solo],
    'POST /api/v1/me/mfa': [200, { secret: 'JBSWY3DPEHPK3PXP', uri }],
  })
  const passwords = await screen.findAllByLabelText('Mot de passe')
  fireEvent.change(passwords[passwords.length - 1], { target: { value: 'secret-de-test' } })
  fireEvent.click(screen.getByRole('button', { name: 'Activer' }))
  const image = await screen.findByAltText('QR code de la double authentification')
  expect(image.getAttribute('src')).toMatch(/^data:image\/svg\+xml/)
})

test('une création de client propose la fiche proche au lieu d’un doublon', async () => {
  useActiveEstablishment.setState({ byOrganisation: { a: 'e1' } })
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['customer.view', 'customer.create'], modules: { pms: 'actif' } },
  }
  const candidate = { id: 'c1', number: 'C000001', name: 'Jean Mukendi', reasons: ['telephone'] }
  open('/clients', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/customers?q=&kind=&status=&page=1 @e1': [200, { count: 0, next: null, results: [] }],
    'POST /api/v1/socle/customers @e1': [409, { code: 'DOUBLON_PROBABLE', message: 'x', candidates: [candidate] }],
  })
  fireEvent.change(await screen.findByLabelText('Nom'), { target: { value: 'Mukendi' } })
  fireEvent.click(screen.getByRole('button', { name: 'Créer' }))
  expect(await screen.findByRole('link', { name: 'Jean Mukendi (C000001)' })).toBeTruthy()
  expect(screen.getByText(/même téléphone/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Créer quand même' })).toBeTruthy()
})

test('le planning montre les réservations et le motif d’un déplacement refusé', async () => {
  const iso = (offset: number) => new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10)
  const start = iso(-1)
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['reservation.view', 'reservation.edit'], modules: { pms: 'actif' } },
  }
  const bar = {
    room_type_id: 't1', status: 'confirmee', customer_name: 'Awa Diallo', persons: 2,
    overbooked: false, version: 1, arrival: iso(1), departure: iso(3),
  }
  open('/planning', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    [`GET /api/v1/pms/planning?start=${start}&days=14 @e1`]: [200, {
      start, days: 14,
      types: [{ id: 't1', code: 'DBL', name: 'Double', free: Array(14).fill(1) }],
      rooms: [{ id: 'r1', number: '101', floor: '', room_type_id: 't1', cleanliness: 'propre' }],
      blocks: [],
      reservations: [
        { ...bar, id: 'a', number: 'RES-1', room_id: 'r1' },
        { ...bar, id: 'b', number: 'RES-2', room_id: null },
      ],
    }],
    'POST /api/v1/pms/reservations/a/move @e1': [
      400, { code: 'CHAMBRE_INDISPONIBLE', message: 'Cette chambre n’est pas libre.' },
    ],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  const placed = await screen.findByRole('button', { name: /RES-1/ })
  expect(screen.getByText('À placer')).toBeTruthy()
  expect(screen.getByRole('button', { name: /RES-2/ })).toBeTruthy()
  fireEvent.keyDown(placed, { key: 'ArrowRight', altKey: true })
  expect((await screen.findByRole('alert')).textContent).toBe('Cette chambre n’est pas libre.')
})

test('les listes du jour comptent les arrivées et montrent le refus d’arrivée sans pièce', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['reservation.view', 'stay.check_in'], modules: { pms: 'actif' } },
  }
  const row = {
    id: 'a', number: 'RES-1', status: 'confirmee', customer_id: 'c1', customer_name: 'Awa Diallo',
    room_type_id: 't1', room_type_code: 'DBL', room_id: null, room_number: null, plan_code: 'RO',
    source_code: 'COMPTOIR', arrival: '2030-01-01', departure: '2030-01-03', nights_count: 2,
    adults: 2, children_ages: [], total: '185.60', currency: 'USD', option_expires_at: null,
    overbooked: false, room_cleanliness: null, expected_arrival_time: '15:00:00', guest_requests: '', care_instructions: [],
  }
  open('/aujourdhui', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/pms/today @e1': [200, { date: '2030-01-01', arrivals: [row], departures: [], in_house: [], no_shows: [] }],
    'GET /api/v1/pms/free-rooms?type=t1&arrival=2030-01-01&departure=2030-01-03&exclude=a @e1': [
      200, [{ id: 'r1', number: '101', floor: '1', cleanliness: 'propre', occupied: false }],
    ],
    'POST /api/v1/pms/reservations/a/check-in @e1': [
      400, { code: 'IDENTITE_MANQUANTE', message: 'Enregistrez d’abord une pièce d’identité.' },
    ],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  expect(await screen.findByRole('tab', { name: 'Arrivées (1)' })).toBeTruthy()
  expect(screen.getByText(/attendu à 15:00/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: "Enregistrer l'arrivée" }))
  await screen.findByRole('option', { name: /101/ })
  fireEvent.click(screen.getByRole('button', { name: "Enregistrer l'arrivée" }))
  expect((await screen.findByRole('alert')).textContent).toBe('Enregistrez d’abord une pièce d’identité.')
  expect(screen.getByRole('link', { name: "Enregistrer la pièce d'identité du client" })).toBeTruthy()
})

test('la femme de chambre voit ses tâches, ne commence pas une chambre « ne pas déranger »', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['housekeeping.execute', 'room_issue.report'], modules: { pms: 'actif' } },
  }
  const task = {
    id: 't1', day: '2030-01-01', room_id: 'r1', room_number: '102', floor: '1', room_type_code: 'DBL',
    cleanliness: 'sale', reason: 'recouche', priority: 20, status: 'a_faire', assignee_id: 'm1',
    assignee_name: 'Awa', started_at: null, finished_at: null, requests: 'Oreiller ferme',
    service_request: 'ne_pas_deranger',
  }
  open('/mes-taches', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/pms/housekeeping/my-tasks @e1': [200, [task]],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  expect(await screen.findByText('Chambre 102')).toBeTruthy()
  expect(screen.getByText('Consignes : Oreiller ferme')).toBeTruthy()
  expect((screen.getByRole('button', { name: 'Commencé' }) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByRole('button', { name: 'Le client accepte le ménage' })).toBeTruthy()
})

test('la fin du ménage dit si le linge a été remplacé', async () => {
  const task = {
    id: 'k1', day: '2030-01-01', room_id: 'r1', room_number: '102', floor: '1', room_type_code: 'DBL', cleanliness: 'en_cours', reason: 'recouche', priority: 20, status: 'en_cours',
    assignee_id: 'm1', assignee_name: 'Aline', started_at: null, finished_at: null, requests: '', service_request: null, asks_linen: true,
  }
  pointOfSale('/mes-taches', ['housekeeping.execute', 'room_issue.report'], { 'GET /api/v1/pms/housekeeping/my-tasks @e1': [200, [task]], 'POST /api/v1/pms/housekeeping/tasks/k1/finish @e1': [200, task] })
  const changed = await screen.findByLabelText('Linge remplacé') as HTMLInputElement
  expect(changed.checked).toBe(false)
  fireEvent.click(changed)
  fireEvent.click(screen.getByRole('button', { name: 'Terminé' }))
  await waitFor(() => expect(sentTo('/tasks/k1/finish').length).toBe(1))
  expect(posted('/tasks/k1/finish')).toEqual({ linen_changed: true })
})

test('l’arrivée par lot d’un groupe dit quelle chambre a été refusée', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['reservation.view', 'reservation.create', 'reservation.edit', 'stay.check_in'], modules: { pms: 'actif' } },
  }
  const row = {
    status: 'confirmee', customer_id: 'c1', customer_name: 'ONG Santé', room_type_id: 't1', room_type_code: 'DBL',
    room_id: null, room_number: null, plan_code: 'RO', source_code: 'COMPTOIR', arrival: '2030-01-01', departure: '2030-01-03',
    nights_count: 2, adults: 2, children_ages: [], total: '185.60', currency: 'USD', option_expires_at: null,
    overbooked: false, group_id: 'g1',
  }
  open('/groupes/g1', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/pms/groups/g1 @e1': [200, {
      id: 'g1', number: 'GRP-1', name: 'Mission', leader_id: 'c1', leader_name: 'ONG Santé', billing: 'responsable',
      rooms: 2, arrival: '2030-01-01', departure: '2030-01-03', notes: '', total: '371.20', currency: 'USD',
      reservations: [{ ...row, id: 'a', number: 'RES-1' }, { ...row, id: 'b', number: 'RES-2' }],
    }],
    'GET /api/v1/pms/room-types @e1': [200, [{ id: 't1', code: 'DBL', name: 'Double', status: 'actif' }]],
    'GET /api/v1/pms/rate-plans @e1': [200, [{ id: 'p1', code: 'RO', name: 'Chambre seule', status: 'actif' }]],
    'GET /api/v1/pms/sources @e1': [200, []],
    'POST /api/v1/pms/groups/g1/rooms @e1': [201, {}],
    'POST /api/v1/pms/groups/g1/check-in @e1': [200, [
      { reservation_id: 'a', number: 'RES-1', done: true, room: '101', code: '', message: '' },
      { reservation_id: 'b', number: 'RES-2', done: false, room: '', code: 'CHAMBRE_OBLIGATOIRE', message: 'Attribuez une chambre.' },
    ]],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  fireEvent.click(await screen.findByRole('button', { name: 'Tout cocher ou décocher' }))
  fireEvent.click(screen.getByRole('button', { name: "Enregistrer l'arrivée (2 chambres)" }))
  expect(await screen.findByText('RES-1 : arrivée enregistrée, chambre 101')).toBeTruthy()
  expect(screen.getByText('RES-2 : Attribuez une chambre.')).toBeTruthy()
  // Seule la chambre refusée reste cochée, prête à être reprise.
  expect((screen.getByRole('checkbox', { name: 'RES-1' }) as HTMLInputElement).checked).toBe(false)
  expect((screen.getByRole('checkbox', { name: 'RES-2' }) as HTMLInputElement).checked).toBe(true)
  fireEvent.change(screen.getByLabelText('Occupants'), { target: { value: 'Awa Diallo\nMarie;Ba Ndiaye' } })
  expect(screen.getByText('RES-1 → Awa Diallo')).toBeTruthy()
  expect(screen.getByText('RES-2 → Marie Ba Ndiaye')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter des chambres' }))
  // Les dates du groupe sont proposées, et modifiables.
  expect((screen.getByLabelText('Arrivée') as HTMLInputElement).value).toBe('2030-01-01')
  fireEvent.click(screen.getByRole('button', { name: 'Réserver toutes les chambres' }))
  await vi.waitFor(() => expect(screen.queryByLabelText('Arrivée')).toBeNull())
})

test('le client remplit son pré-enregistrement sans compte', async () => {
  open('/pre-enregistrement/jeton', {
    'GET /api/v1/me': [403, { code: 'NON_AUTHENTIFIE' }],
    'GET /api/v1/pms/public/pre-registration/jeton': [200, {
      hotel: 'Hôtel du Lac', arrival: '2030-01-01', departure: '2030-01-03', room_type: 'Double', submitted: false,
    }],
    'POST /api/v1/pms/public/pre-registration/jeton': [204, null],
  })
  expect(await screen.findByRole('heading', { name: 'Hôtel du Lac' })).toBeTruthy()
  for (const [label, value] of [['Prénom', 'Awa'], ['Nom', 'Diallo'], ['Numéro de la pièce', 'OP-1']]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } })
  }
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer ma fiche' }))
  expect(await screen.findByText(/votre fiche est reçue/)).toBeTruthy()
})

test('le client étranger lit la page en anglais et peut changer de langue sans perdre sa saisie', async () => {
  open('/pre-enregistrement/jeton?lang=en', {
    'GET /api/v1/me': [403, { code: 'NON_AUTHENTIFIE' }],
    'GET /api/v1/pms/public/pre-registration/jeton': [200, {
      hotel: 'Hôtel du Lac', arrival: '2030-01-05', departure: '2030-01-07', room_type: 'Double room', submitted: false,
    }],
    'POST /api/v1/pms/public/pre-registration/jeton': [404, { code: 'LIEN_INVALIDE', message: 'Ce lien n’est plus valable.' }],
  })
  expect(await screen.findByText('Your stay from 5 Jan 2030 to 7 Jan 2030, Double room.')).toBeTruthy()
  expect(document.documentElement.lang).toBe('en')
  fireEvent.change(screen.getByLabelText('First name'), { target: { value: 'Awa' } })
  fireEvent.click(screen.getByRole('button', { name: 'Lire cette page en français' }))
  expect((await screen.findByLabelText('Prénom') as HTMLInputElement).value).toBe('Awa')
  fireEvent.click(screen.getByRole('button', { name: 'Read this page in English' }))
  fireEvent.change(await screen.findByLabelText('Last name'), { target: { value: 'Diallo' } })
  fireEvent.change(screen.getByLabelText('Document number'), { target: { value: 'OP-1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send my form' }))
  expect(await screen.findByText(/no longer valid/)).toBeTruthy()
})

test('le PDF d’une confirmation déjà envoyée s’ouvre encore', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['reservation.view', 'reservation.edit'], modules: { pms: 'actif' } },
  }
  const sent = {
    id: 'k1', created_at: '2030-01-01T10:00:00Z', email: 'awa@example.test', status: 'envoye', attempts: 1,
    next_attempt_at: null, sent_at: '2030-01-01T10:00:05Z', with_prices: true, current: true,
  }
  const opened = vi.fn()
  vi.stubGlobal('open', opened)
  URL.createObjectURL = () => 'blob:essai'
  open('/reservations/r1', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/pms/reservations/r1 @e1': [200, {
      id: 'r1', number: 'RES-1', status: 'confirmee', customer_id: 'c1', customer_name: 'Awa Diallo', room_type_id: 't1',
      room_type_code: 'DBL', room_id: null, room_number: null, plan_code: 'RO', source_code: 'COMPTOIR', arrival: '2030-01-05',
      departure: '2030-01-07', nights_count: 2, adults: 2, children_ages: [], total: '185.60', total_ht: '160.00', currency: 'USD',
      nights: [], deposits: [], deposit_due: '0', deposit_paid: '0', penalty_now: '0', penalty: '0', watchlist: 'aucune', care_instructions: [],
      pre_registration: null, stay: null, group_id: null, policy: {}, version: 1,
    }],
    'GET /api/v1/pms/reservations/r1/confirmations @e1': [200, { default_email: 'awa@example.test', default_prices: true, rows: [sent] }],
    'POST /api/v1/pms/reservations/r1/confirmations @e1': [201, sent],
    'GET /api/v1/pms/confirmations/k1/pdf @e1': [200, {}],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  expect(await screen.findByText(/envoyée · awa@example.test/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Voir le PDF' }))
  await vi.waitFor(() => expect(opened).toHaveBeenCalledWith('blob:essai', '_blank'))
})

test('une relance part avec le message et l’adresse relus à l’écran', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['reminder.send'], modules: { socle: 'actif' } },
  }
  open('/relances', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/reminders/overdue @e1': [200, {
      messages: { fr: { 1: 'Premier message', 2: 'Deuxième message', 3: 'Dernier message' }, en: { 2: 'Second message' } },
      customers: [{
        customer_id: 'c1', customer_name: 'Mines SA', is_company: true, email: 'compta@example.test', language: 'fr', level: 2, ready: true,
        exhausted: false, reminded_today: false, late: 20, totals: [{ currency: 'USD', amount: '300.00' }],
        credits: [{ currency: 'USD', amount: '50.00' }],
        invoices: [{
          invoice_id: 'i1', number: 'FAC-1', due_date: '2030-01-01', currency: 'USD', balance: '300.00', late: 20,
          reminders: 1, last: '2030-01-05', pause: '', ready: true,
        }],
      }],
    }],
    'GET /api/v1/socle/reminders @e1': [200, []],
    'POST /api/v1/socle/reminders @e1': [201, { id: 'r1' }],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  expect(await screen.findByText(/encaissements non affectés/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Préparer la relance' }))
  const message = () => screen.getByLabelText('Message') as HTMLTextAreaElement
  const language = (value: string) => fireEvent.change(screen.getByLabelText('Langue de la lettre et du message'), { target: { value } })
  expect(message().value).toBe('Deuxième message')
  language('en')
  expect(message().value).toBe('Second message')
  language('fr')
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la relance' }))
  const sent = () => vi.mocked(fetch).mock.calls.find(([url, init]) => url === '/api/v1/socle/reminders' && init?.method === 'POST')
  await vi.waitFor(() => expect(sent()).toBeTruthy())
  expect(JSON.parse(String(sent()?.[1]?.body))).toMatchObject({
    customer_id: 'c1', message: 'Deuxième message', email: 'compta@example.test', handed: false, language: 'fr',
  })
})

test('le détail de santé ne se lit que sur demande', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['customer.view', 'health_note.view'], modules: { socle: 'actif', pms: 'actif' } },
  }
  open('/clients/c1', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/customers/c1 @e1': [200, {
      id: 'c1', number: 'C1', kind: 'personne', display_name: 'Awa Diallo', first_name: 'Awa', last_name: 'Diallo', status: 'actif',
      contacts: [], addresses: [], tax_identifiers: [], language: 'fr', is_walk_in: false, has_sensitive: false, version: 1,
    }],
    'GET /api/v1/pms/customers/c1/health-notes @e1': [200, [{
      id: 'n1', customer_id: 'c1', customer_name: 'Awa Diallo', instruction: 'Literie sans plumes', created_at: '2030-01-01T10:00:00Z', added_by: 'Jean',
    }]],
    'POST /api/v1/pms/health-notes/n1/reveal @e1': [200, { detail: 'Allergie aux plumes' }],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  expect(await screen.findByText(/Literie sans plumes/)).toBeTruthy()
  const revealed = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith('/reveal'))
  expect(revealed()).toHaveLength(0)
  expect(screen.queryByRole('button', { name: 'Ajouter une consigne de santé' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Lire le détail (journalisé)' }))
  expect(await screen.findByText('Allergie aux plumes')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Masquer' }))
  expect(screen.queryByText('Allergie aux plumes')).toBeNull()
  expect(revealed()).toHaveLength(1)
})

test('le tableau de bord ne montre que ce que la personne peut lire, dans le format de date réglé', async () => {
  const here = {
    ...context(),
    date_format: 'YYYY-MM-DD',
    menus: [menu('pms', ['menu.pms.today', '/aujourdhui'], ['menu.pms.closure', '/cloture'])],
    establishment: { id: 'e1', permissions: ['reservation.view', 'closure.run'], modules: { pms: 'actif' } },
  }
  const row = {
    id: 'a', number: 'RES-1', status: 'confirmee', customer_name: 'Awa Diallo', room_type_code: 'DBL', room_id: null,
    room_number: null, arrival: '2030-01-01', departure: '2030-01-03', nights_count: 2, adults: 2, children_ages: [],
    balance: null, pre_registered: true, care_instructions: [], watchlist: 'aucune', guest_requests: '', expected_arrival_time: null,
  }
  open('/', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, { ...context(), date_format: 'DD/MM/YYYY' }],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/pms/today @e1': [200, { date: '2030-01-01', arrivals: [row], departures: [], in_house: [], no_shows: [] }],
    'GET /api/v1/pms/closure/check @e1': [200, { day: '2030-01-01', clock_day: '2030-01-02', blockers: [], warnings: [] }],
  })
  fireEvent.click(await screen.findByRole('button', { name: /Hôtel Kinshasa/ }))
  expect(await screen.findByRole('heading', { name: 'Hôtel Kinshasa' })).toBeTruthy()
  expect(await screen.findByRole('cell', { name: 'Awa Diallo' })).toBeTruthy()
  expect(await screen.findByRole('link', { name: /attend sa clôture/ })).toBeTruthy()
  expect(screen.getByRole('link', { name: '1 pré-enregistrement à vérifier' })).toBeTruthy()
  // Ni rapport, ni ménage, ni facture : aucun droit, donc ni carte ni appel.
  expect(screen.queryByText('État des chambres')).toBeNull()
  expect(vi.mocked(fetch).mock.calls.some(([url]) => /closures|board|invoices/.test(String(url)))).toBe(false)
  // La recherche d'écran mène à l'écran trouvé, au format de date de l'établissement.
  const search = screen.getByLabelText('Rechercher un écran')
  fireEvent.change(search, { target: { value: 'aujourd' } })
  fireEvent.keyDown(search, { key: 'Enter' })
  expect(await screen.findByText("Journée d'exploitation du 2030-01-01")).toBeTruthy()
})

test('le relevé d’un client s’affiche par devise et s’ouvre en PDF dans la langue choisie', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['customer.view'], modules: { socle: 'actif' } },
  }
  const year = new Date().getFullYear()
  vi.stubGlobal('open', vi.fn())
  URL.createObjectURL = () => 'blob:essai'
  open('/clients/c1', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/customers/c1 @e1': [200, {
      id: 'c1', number: 'C000001', name: 'Mines SA', kind: 'societe', status: 'actif', category: 'societe', company_name: 'Mines SA',
      contacts: [], addresses: [], language: '', currency: '', notes: '', version: 1, is_walk_in: false,
    }],
    'GET /api/v1/socle/customers/c1/account @e1': [200, { credits: [], invoices: [], totals: [] }],
    [`GET /api/v1/socle/customers/c1/statement?from=${year}-01-01 @e1`]: [200, [{
      currency: 'USD', opening: '10.00', debit: '116.00', credit: '0.00', closing: '126.00',
      lines: [{ date: `${year}-01-05`, kind: 'facture', reference: 'FAC-1', debit: '116.00', credit: '0.00', balance: '126.00' }],
    }]],
    [`GET /api/v1/socle/customers/c1/statement/pdf?from=${year}-01-01&language=en @e1`]: [200, {}],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  fireEvent.click(await screen.findByRole('button', { name: 'Afficher le relevé' }))
  expect(await screen.findByText('Compte en USD')).toBeTruthy()
  expect(screen.getByText('Solde précédent')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Langue du relevé'), { target: { value: 'en' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ouvrir le relevé en PDF' }))
  await vi.waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith(`statement/pdf?from=${year}-01-01&language=en`))).toBe(true))
})

test('le comptage de caisse additionne les coupures et les envoie en détail', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['cash.use'], modules: { socle: 'actif' } },
  }
  const count = { opening_float: '50.00', expected: null, counted: null, difference: null, denominations: [] }
  open('/caisse', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/cash-sessions/current @e1': [200, {
      id: 's1', status: 'en_cloture', register_code: 'R1', register_name: 'Réception', opened_at: '2026-12-22T08:00:00Z', blind: true,
      counts: [{ ...count, currency: 'USD', faces: ['50', '20'] }, { ...count, currency: 'XAF', faces: [] }], movements: [], other_methods: [],
    }],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  fireEvent.change(await screen.findByLabelText('Coupures de 50 USD'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Pièces et autres (USD)'), { target: { value: '1.10' } })
  expect(screen.getByText(/Compté en USD : 101,10 USD/)).toBeTruthy()
  // Rien n'est saisi en francs : le navigateur demande au moins un zéro.
  expect((screen.getByLabelText('Compté en XAF') as HTMLInputElement).required).toBe(true)
  fireEvent.change(screen.getByLabelText('Compté en XAF'), { target: { value: '0' } })
  fireEvent.click(screen.getByRole('button', { name: 'Fermer la session' }))
  await vi.waitFor(() => {
    const call = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith('/close'))
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      counted: { USD: '101.10', XAF: '0.00' }, denominations: { USD: { 50: 2 }, XAF: {} }, reason: '',
    })
  })
})

test('les factures d’une période se téléchargent pour un tableur', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['invoice.view'], modules: { socle: 'actif' } },
  }
  URL.createObjectURL = () => 'blob:essai'
  const clicked = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
  open('/factures', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/invoices?status=&kind=&q=&page=1 @e1': [200, { count: 0, next: null, results: [] }],
    'GET /api/v1/socle/exports/invoices?from=2026-01-01&to=2026-01-31 @e1': [200, {}],
    'GET /api/v1/socle/exports/invoices?from=2020-01-01&to=2026-01-31 @e1': [409, { code: 'EXPORT_TROP_GRAND', message: 'Période trop longue' }],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  fireEvent.change(await screen.findByLabelText('Du'), { target: { value: '2026-01-01' } })
  fireEvent.change(screen.getByLabelText('Au'), { target: { value: '2026-01-31' } })
  fireEvent.click(screen.getByRole('button', { name: 'Télécharger (Excel)' }))
  await vi.waitFor(() => expect(clicked).toHaveBeenCalledOnce())
  fireEvent.change(screen.getByLabelText('Du'), { target: { value: '2020-01-01' } })
  fireEvent.click(await screen.findByRole('button', { name: 'Télécharger (Excel)' }))
  expect(await screen.findByText(/Période trop longue/)).toBeTruthy()
  clicked.mockRestore()
})

test('le relevé s’envoie par e-mail, avec une confirmation s’il est déjà parti', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['customer.view', 'reminder.send'], modules: { socle: 'actif' } },
  }
  const year = new Date().getFullYear()
  const path = '/api/v1/socle/customers/c1/statement/sendings'
  open('/clients/c1', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/customers/c1 @e1': [200, {
      id: 'c1', number: 'C000001', name: 'Mines SA', kind: 'societe', status: 'actif', category: 'societe', company_name: 'Mines SA',
      contacts: [
        { channel: 'email', value: 'autre@mines.test', is_primary: false, note: '' },
        { channel: 'email', value: 'compta@mines.test', is_primary: true, note: '' },
      ],
      addresses: [], language: '', currency: '', notes: '', version: 1, is_walk_in: false,
    }],
    'GET /api/v1/socle/customers/c1/account @e1': [200, { credits: [], invoices: [], totals: [] }],
    [`GET /api/v1/socle/customers/c1/statement?from=${year}-01-01 @e1`]: [200, [{ currency: 'USD', opening: '0.00', debit: '116.00', credit: '0.00', closing: '116.00', lines: [] }]],
    [`GET ${path} @e1`]: [200, [{ id: 'r1', day: '2026-01-05', start: null, end: '2026-01-05', language: 'fr', email: 'compta@mines.test', status: 'echec', sent_at: null }]],
    [`POST ${path} @e1`]: [409, { code: 'DEJA_ENVOYE', message: 'Déjà envoyé' }],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  fireEvent.click(await screen.findByRole('button', { name: 'Afficher le relevé' }))
  expect(await screen.findByText(/non envoyé/)).toBeTruthy()
  expect((screen.getByLabelText('E-mail du client') as HTMLInputElement).value).toBe('compta@mines.test')
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer le relevé' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Envoyer quand même' }))
  const bodies = () => vi.mocked(fetch).mock.calls
    .filter(([url, init]) => String(url).endsWith('/sendings') && init?.method === 'POST')
    .map(([, init]) => JSON.parse(String(init?.body)))
  await vi.waitFor(() => expect(bodies()).toHaveLength(2))
  expect(bodies().map((b) => b.again)).toEqual([false, true])
  expect(bodies()[0]).toMatchObject({ start: `${year}-01-01`, end: null, email: 'compta@mines.test' })
})

test('un bon cadeau s’ouvre en PDF, les noms hors de l’adresse ; pas un bon épuisé', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['gift_card.manage'], modules: { socle: 'actif' } },
  }
  const card = {
    id: 'g1', code: 'AAAA-BBBB-CCCC', customer_id: 'c1', customer_name: 'Hélène', amount: '100.00', currency: 'USD', balance: '100.00',
    valid_until: '2027-12-22', state: 'actif', sale_number: 'ENC-1', created_at: '2026-12-22T08:00:00Z',
  }
  const spent = { ...card, id: 'g2', code: 'DDDD-EEEE-FFFF', balance: '0.00', state: 'epuise' }
  vi.stubGlobal('open', vi.fn())
  URL.createObjectURL = () => 'blob:essai'
  open('/bons-cadeaux', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/gift-cards?q= @e1': [200, [card, spent]],
    'GET /api/v1/socle/gift-cards/g1 @e1': [200, { ...card, uses: [] }],
    'GET /api/v1/socle/gift-cards/g2 @e1': [200, { ...spent, uses: [] }],
    'POST /api/v1/socle/gift-cards/g1/document @e1': [200, {}],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  fireEvent.click(await screen.findByRole('button', { name: spent.code }))
  expect(await screen.findByText(/ENC-1/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Ouvrir le bon en PDF' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: card.code }))
  fireEvent.change(await screen.findByLabelText('Pour (facultatif)'), { target: { value: 'Maman' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ouvrir le bon en PDF' }))
  await vi.waitFor(() => expect(window.open).toHaveBeenCalledOnce())
  const call = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith('/g1/document'))
  expect(JSON.parse(String(call?.[1]?.body))).toEqual({ to: 'Maman', sender: '', language: '', message: '' })
})

test('une réservation déjà faite rejoint un groupe, une chambre cochée en sort', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['reservation.view', 'reservation.edit', 'credit.override'], modules: { pms: 'actif' } },
  }
  const row = {
    status: 'confirmee', customer_id: 'c1', customer_name: 'ONG Santé', room_type_id: 't1', room_type_code: 'DBL',
    room_id: null, room_number: null, plan_code: 'RO', source_code: 'COMPTOIR', arrival: '2030-01-01', departure: '2030-01-03',
    nights_count: 2, adults: 2, children_ages: [], total: '185.60', currency: 'USD', option_expires_at: null,
    overbooked: false, group_id: 'g1',
  }
  open('/groupes/g1', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/pms/groups/g1 @e1': [200, {
      id: 'g1', number: 'GRP-1', name: 'Mission', leader_id: 'c1', leader_name: 'ONG Santé', billing: 'responsable',
      rooms: 2, arrival: '2030-01-01', departure: '2030-01-03', notes: '', total: '371.20', currency: 'USD',
      reservations: [{ ...row, id: 'a', number: 'RES-1' }, { ...row, id: 'b', number: 'RES-2' }],
    }],
    'GET /api/v1/pms/reservations?status=option,confirmee&ungrouped=true&q= @e1': [200, { results: [{ ...row, id: 'z', number: 'RES-9', customer_name: 'Awa Diallo', group_id: null }] }],
    'POST /api/v1/pms/groups/g1/attach @e1': [409, { code: 'PLAFOND_DEPASSE', message: 'Plafond dépassé' }],
    'POST /api/v1/pms/groups/g1/detach @e1': [200, {}],
  })
  const sent = (end: string) => vi.mocked(fetch).mock.calls
    .filter(([url, init]) => String(url).endsWith(end) && init?.method === 'POST')
    .map(([, init]) => JSON.parse(String(init?.body)))
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  fireEvent.click(await screen.findByRole('button', { name: 'Rattacher une réservation' }))
  expect(screen.getByText(/sera facturé au responsable/)).toBeTruthy()
  fireEvent.click(await screen.findByRole('button', { name: 'Rattacher RES-9' }))
  vi.spyOn(window, 'prompt').mockReturnValue('Accord')
  fireEvent.click(await screen.findByRole('button', { name: /[Aa]ccepter/ }))
  await vi.waitFor(() => expect(sent('/attach')).toHaveLength(2))
  expect(sent('/attach')[1]).toEqual({ reservation_id: 'z', override_reason: 'Accord', accept_over_limit: true })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.click(screen.getByRole('checkbox', { name: 'RES-2' }))
  fireEvent.click(screen.getByRole('button', { name: 'Retirer 1 chambre du groupe' }))
  await vi.waitFor(() => expect(sent('/detach')).toEqual([{ reservation_ids: ['b'], override_reason: '', accept_over_limit: false }]))
})

test('le logo d’un établissement se choisit, se voit et se retire', async () => {
  URL.createObjectURL = () => 'blob:logo'
  const hotel = {
    id: 'e1', code: 'HTL', name: 'Hôtel du Lac', type: 'hotel', status: 'actif', legal_entity_id: 'l1', parent_id: null,
    address: '', phone: '', email: '', timezone: 'UTC', language: 'fr', main_currency: 'USD', accepted_currencies: ['USD'],
    cutover_time: '06:00:00', logo_id: null as string | null, version: 1,
  }
  open('/etablissements/e1', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, { ...context(), permissions: ['establishment.view', 'establishment.edit'] }],
    'GET /api/v1/establishments/e1': [200, hotel],
    'POST /api/v1/establishments/e1/logo': [200, hotel],
    'GET /api/v1/establishments/e1/logo': [200, {}],
    'DELETE /api/v1/establishments/e1/logo': [200, hotel],
  })
  const input = await screen.findByLabelText('Choisir le logo')
  hotel.logo_id = 'f1'
  fireEvent.change(input, { target: { files: [new File(['x'], 'logo.png', { type: 'image/png' })] } })
  expect(((await screen.findByAltText('Logo de Hôtel du Lac')) as HTMLImageElement).src).toBe('blob:logo')
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  hotel.logo_id = null
  fireEvent.click(screen.getByRole('button', { name: 'Retirer le logo' }))
  expect(await screen.findByText('Aucun logo.')).toBeTruthy()
})

test('les relevés partent en une fois, sauf aux clients déjà servis ou sans adresse', async () => {
  const here = {
    ...context(),
    establishment: { id: 'e1', permissions: ['reminder.send'], modules: { socle: 'actif' } },
  }
  const last = { id: 's1', day: '2030-01-31', start: null, end: '2030-01-31', language: 'fr', email: 'b@example.test', status: 'envoye', sent_at: null }
  const client = (id: string, name: string, more = {}) => ({
    customer_id: id, customer_name: name, email: `${id}@example.test`, language: 'fr', balances: [{ currency: 'USD', amount: '300.00' }], last: null, sent: false, ...more,
  })
  open('/releves', {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, here],
    'GET /api/v1/socle/statement-sendings/owing? @e1': [200, [
      client('a', 'Mines SA'), client('b', 'ONG Santé', { last, sent: true }), client('c', 'Sans adresse', { email: '' }), client('d', 'Autre SA'),
    ]],
    'GET /api/v1/socle/statement-sendings @e1': [200, [{ ...last, customer_id: 'b', customer_name: 'ONG Santé' }]],
    'POST /api/v1/socle/statement-sendings @e1': [200, [
      { customer_id: 'a', done: true, code: '', message: '' },
      { customer_id: 'c', done: false, code: 'RELEVE_VIDE', message: 'Aucun mouvement.' },
    ]],
  })
  fireEvent.change(await screen.findByLabelText('Établissement actif'), { target: { value: 'e1' } })
  fireEvent.change(await screen.findByLabelText('Depuis le'), { target: { value: '' } })
  const box = (name: string) => screen.getByRole('checkbox', { name }) as HTMLInputElement
  await screen.findByRole('checkbox', { name: 'Mines SA' })
  expect([box('Mines SA').checked, box('ONG Santé').checked, box('Sans adresse').disabled]).toEqual([true, false, true])
  fireEvent.change(screen.getByLabelText(/Pas d'e-mail/), { target: { value: 'c@example.test' } })
  fireEvent.click(box('Autre SA'))
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer 2 relevés' }))
  expect(await screen.findByText('Sans adresse : Aucun mouvement.')).toBeTruthy()
  expect(screen.getByText(/^1 relevé part par e-mail/)).toBeTruthy()
  const sent = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'POST')
  expect(JSON.parse(String(sent?.[1]?.body)).items).toEqual([
    { customer_id: 'a', email: 'a@example.test', again: false }, { customer_id: 'c', email: 'c@example.test', again: false },
  ])
})

function pointOfSale(path: string, permissions: string[], replies: Record<string, Reply>) {
  useActiveEstablishment.setState({ byOrganisation: { a: 'e1' } })
  const all: Record<string, Reply> = {
    'GET /api/v1/me': [200, solo],
    'GET /api/v1/me/context': [200, context()],
    'GET /api/v1/me/context @e1': [200, {
      ...context(), establishment: { id: 'e1', permissions, modules: { pos: 'actif' } },
    }],
    'GET /api/v1/pos/terminals/current/servers @e1': [200, { lock_seconds: 60, servers: [] }],
    'GET /api/v1/pos/setup @e1': [200, { currency: 'USD', prices_include_tax: true, sales_families: [{ code: 'restauration', name: 'Restauration' }], registers: [] }],
    ...replies,
  }
  open(path, all)
  // Un test peut changer une réponse en cours de route.
  return all
}

const dish = {
  id: 'i1', category_id: 'c1', category_name: 'Plats', name: 'Poulet', short_name: 'Poulet', translations: {}, description: '',
  allergens: ['lait'], price: null, open_price: false, takeaway_family: '', prepared: true, station_id: null, effective_station: 'Cuisine',
  photo_id: null, hours: [], outlet_ids: [], group_ids: [], sold_out: false, remaining_quantity: null, blockers: ['sans_prix'],
  untaxed: true, display_order: 0, status: 'actif', version: 1, is_menu: false, steps: [], price_rules: [], current_price: null,
}

test('la carte signale un article sans prix et une famille sans taxe', async () => {
  pointOfSale('/carte', ['menu_item.view'], {
    'GET /api/v1/pos/menu-items @e1': [200, [dish]],
    'GET /api/v1/pos/categories @e1': [200, []],
  })
  expect(await screen.findByText('Sans prix : pas en vente')).toBeTruthy()
  expect(screen.getByText('Aucune taxe sur cette famille')).toBeTruthy()
  expect(screen.getByText('Prix en USD, taxes comprises.')).toBeTruthy()
  // Sans le droit de modifier, rien ne le propose.
  expect(screen.queryByRole('button', { name: 'Modifier Poulet' })).toBeNull()
})

test('un article se marque épuisé en un geste', async () => {
  pointOfSale('/articles-epuises', ['menu_item.set_availability'], {
    'GET /api/v1/pos/menu-items @e1': [200, [{ ...dish, blockers: [] }]],
    'POST /api/v1/pos/menu-items/i1/availability @e1': [200, { ...dish, sold_out: true }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Marquer Poulet épuisé' }))
  await vi.waitFor(() => {
    const sent = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith('/availability'))
    expect(JSON.parse(String(sent?.[1]?.body))).toEqual({ sold_out: true, until_further_notice: false })
  })
})

test('un appareil révoqué le dit et peut être déclaré de nouveau', async () => {
  localStorage.setItem('nodinno.terminal.a.e1', 'ancienne')
  pointOfSale('/cet-appareil', ['order.view'], {
    'GET /api/v1/pos/terminals/current @e1': [409, { code: 'TERMINAL_REVOQUE', message: 'Ce terminal est révoqué.' }],
    'POST /api/v1/pos/terminals/pair @e1': [200, { key: 'nouvelle', terminal: {} }],
  })
  expect((await screen.findByRole('alert')).textContent).toBe('Ce terminal est révoqué.')
  fireEvent.change(screen.getByLabelText('Code du responsable'), { target: { value: 'ABCD-2345' } })
  fireEvent.click(screen.getByRole('button', { name: 'Associer cet appareil' }))
  await vi.waitFor(() => expect(localStorage.getItem('nodinno.terminal.a.e1')).toBe('nouvelle'))
  localStorage.clear()
})

const tables = [
  { id: 't1', number: '1', seats: 4, shape: 'carree', x: 0, y: 0 },
  { id: 't2', number: '2', seats: 2, shape: 'ronde', x: 3, y: 0 },
]
const outletRow = { id: 'o1', code: 'REST', name: 'Restaurant', kind: 'salle', services: [], register_ids: ['r1'], status: 'actif', version: 1 }
const serviceState = {
  outlet_id: 'o1', columns: 24, areas: [{ id: 'z1', name: 'Salle', tables }], sessions: [{ id: 's1', register_name: 'Caisse 1', mine: false }],
  orders: [{ id: 'c9', number: 9, table_id: 't2', covers: 2, server_name: 'Léa Kanza', opened_at: new Date().toISOString(), accessible: false, ready: true, unsent: false, billed: false, mode: 'sur_place', room: '', contact_name: '' }],
  reservations: [], room_service: false, now: '12:00',
}
const orderRow = {
  id: 'c1', number: 1, business_date: '2026-12-23', outlet_id: 'o1', outlet_name: 'Restaurant', table_number: '1', session_id: 's1', register_name: 'Caisse 1',
  server_name: 'Jean Martin', mode: 'sur_place', contact_name: '', contact_phone: '', room: '', due_day: null, due_time: null, covers: 2, currency: 'USD', prices_include_tax: true, status: 'ouverte', cancel_reason: '', merged_into_id: null, merged_into_number: null,
  opened_at: new Date().toISOString(), lines: [], tickets: [], subtotal: null, tax: null, total: '0.00', bills: [], pay_first: false, hotel_name: null, version: 1,
}
const cooking = { id: 'g1', name: 'Cuisson', kind: 'choix', minimum: 1, maximum: 1, status: 'actif', version: 1, options: [{ id: 'p1', name: 'Saignant', price: '0' }, { id: 'p2', name: 'À point', price: '0' }] }
const taking = {
  'GET /api/v1/pos/outlets @e1': [200, [outletRow]],
  'GET /api/v1/pos/outlets/o1/service @e1': [200, serviceState],
  'GET /api/v1/pos/orders/c1 @e1': [200, orderRow],
  'GET /api/v1/pos/outlets/o1/sale-menu @e1': [200, {
    categories: [{ id: 'c1', name: 'Plats', color: '#c2410c' }], groups: [cooking], popular: [],
    items: [{ ...dish, price: '12.50', current_price: '12.50', blockers: [] }, { ...dish, id: 'i2', name: 'Steak', price: '20', current_price: '20', blockers: [], group_ids: ['g1'] }],
  }],
} satisfies Record<string, Reply>
const sentTo = (end: string) => vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url).endsWith(end) && init?.method === 'POST')

test('toucher une table libre et ses couverts ouvre une commande', async () => {
  pointOfSale('/salle', ['order.view', 'order.create'], { ...taking, 'POST /api/v1/pos/orders @e1': [201, orderRow] })
  // La table d'un autre serveur dit son état, sans donner accès à sa commande.
  expect((await screen.findByRole('button', { name: /Table 2/ })).textContent).toContain('Léa')
  fireEvent.click(screen.getByRole('button', { name: /Table 1/ }))
  fireEvent.click(await screen.findByRole('button', { name: '2 couverts' }))
  expect(await screen.findByRole('heading', { name: 'Table 1 · n° 1' })).toBeTruthy()
  const init = sentTo('/pos/orders')[0][1]
  expect(JSON.parse(String(init?.body))).toEqual({ outlet_id: 'o1', table_id: 't1', covers: 2, session_id: 's1', share: false })
  expect((init!.headers as Record<string, string>)['Idempotency-Key']).toBeTruthy()
})

test('une commande à emporter demande un nom et une heure', async () => {
  const away = { ...orderRow, table_number: null, mode: 'a_emporter', covers: null, contact_name: 'Awa', due_day: '2026-12-23', due_time: '12:30' }
  pointOfSale('/salle', ['order.view', 'order.create'], { ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, away], 'POST /api/v1/pos/orders @e1': [201, away] })
  fireEvent.click(await screen.findByRole('button', { name: 'À emporter' }))
  // Sans hôtel, pas de service en chambre.
  expect(screen.queryByRole('button', { name: 'En chambre' })).toBeNull()
  fireEvent.change(screen.getByLabelText('Nom du client'), { target: { value: 'Awa ' } })
  // L'heure rapide part de l'horloge du lieu, pas de celle de l'appareil.
  fireEvent.click(screen.getByRole('button', { name: 'Dans 30 min' }))
  fireEvent.click(screen.getByRole('button', { name: 'Commencer la commande' }))
  expect(await screen.findByRole('heading', { name: 'À emporter · Awa · n° 1' })).toBeTruthy()
  expect(JSON.parse(String(sentTo('/pos/orders')[0][1]?.body))).toMatchObject({ mode: 'a_emporter', table_id: null, covers: null, contact_name: 'Awa', due_time: '12:30' })
  expect(await screen.findByText('À remettre à 12:30')).toBeTruthy()
})

test('une table réservée se voit sur le plan et ses clients s\'installent d\'un geste', async () => {
  const expected = { id: 'v1', table_id: 't1', name: 'Awa', covers: 3, note: 'Fenêtre', time: '19:30', version: 4 }
  pointOfSale('/salle', ['order.view', 'order.create'], {
    ...taking, 'GET /api/v1/pos/outlets/o1/service @e1': [200, { ...serviceState, reservations: [expected] }],
    'POST /api/v1/pos/table-reservations/v1/seat @e1': [200, { order_id: 'c1' }],
  })
  const table = await screen.findByRole('button', { name: /Table 1/ })
  expect(table.textContent).toContain('Réservée 19:30')
  fireEvent.click(table)
  fireEvent.click(await screen.findByRole('button', { name: 'Installer Awa' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Installer' }))
  expect(await screen.findByRole('heading', { name: 'Table 1 · n° 1' })).toBeTruthy()
  expect(JSON.parse(String(sentTo('/seat')[0][1]?.body))).toEqual({ version: 4, table_id: 't1', covers: 3, session_id: 's1', server_id: null })
})

const agenda = {
  today: '2026-12-23', may_override: true, may_serve: false, servers: [{ id: 'u2', name: 'Léa Kanza' }],
  outlets: [{ id: 'o1', name: 'Restaurant', tables, sessions: [{ id: 's1', register_name: 'Caisse 1' }] }],
}
const booked = {
  id: 'v1', outlet_id: 'o1', outlet_name: 'Restaurant', table_id: 't1', table_number: '1', day: '2026-12-23', time: '19:30', end_time: '21:30', duration: 120, covers: 2,
  customer_id: null, name: 'Awa', phone: '', email: '', note: '', status: 'a_venir', late: false, forced: false, cancel_reason: '', order_id: null, order_number: null, reminder: '', version: 1,
}
const booking = {
  'GET /api/v1/pos/table-reservations/setup @e1': [200, agenda],
  'GET /api/v1/pos/table-reservations?day=2026-12-23 @e1': [200, [booked]],
  'GET /api/v1/pos/table-reservations/calendar?from=2026-12-21&to=2026-12-27 @e1': [200, [{ day: '2026-12-23', count: 1, covers: 2 }]],
} satisfies Record<string, Reply>

test('une table déjà réservée ne se redonne que sur confirmation d\'un responsable', async () => {
  const taken = 'La table 1 est réservée de 19:30 à 21:30 (Awa).'
  const replies = pointOfSale('/reservations-tables', ['table_reservation.manage'], { ...booking, 'POST /api/v1/pos/table-reservations @e1': [409, { code: 'TABLE_RESERVEE', message: taken }] })
  expect((await screen.findByRole('button', { name: /1 réservation/ })).textContent).toContain('23')
  fireEvent.click(screen.getByRole('button', { name: 'Nouvelle réservation' }))
  fireEvent.change(screen.getByLabelText('Heure'), { target: { value: '20:00' } })
  fireEvent.change(screen.getByLabelText('Table'), { target: { value: 't1' } })
  fireEvent.change(screen.getByLabelText('Nom du client'), { target: { value: 'Max' } })
  fireEvent.click(screen.getByRole('button', { name: 'Réserver' }))
  expect(await screen.findByText(taken)).toBeTruthy()
  replies['POST /api/v1/pos/table-reservations @e1'] = [201, { ...booked, id: 'v2' }]
  fireEvent.click(screen.getByRole('button', { name: 'Réserver quand même' }))
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const [first, second] = sentTo('/table-reservations').map(([, init]) => JSON.parse(String(init?.body)))
  expect(first).toMatchObject({ outlet_id: 'o1', day: '2026-12-23', time: '20:00', table_id: 't1', name: 'Max', force: false })
  expect(second.force).toBe(true)
})

test('l\'accueil qui ne sert pas choisit le serveur de la table', async () => {
  pointOfSale('/reservations-tables', ['table_reservation.manage'], { ...booking, 'POST /api/v1/pos/table-reservations/v1/seat @e1': [200, booked] })
  fireEvent.click(await screen.findByRole('button', { name: 'Installer Awa' }))
  const server = screen.getByLabelText('Serveur') as HTMLSelectElement
  expect(server.required).toBe(true)
  fireEvent.change(server, { target: { value: 'u2' } })
  fireEvent.click(screen.getByRole('button', { name: 'Installer' }))
  await vi.waitFor(() => expect(sentTo('/seat')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/seat')[0][1]?.body)).server_id).toBe('u2')
})

test('une commande prête à emporter se remet depuis la liste, pas celle d\'un autre', async () => {
  const row = {
    id: 'c1', number: 1, outlet_id: 'o1', outlet_name: 'Restaurant', mode: 'a_emporter', contact_name: 'Awa', contact_phone: '+243 81', room: '', due_at: '2099-12-23T11:30:00Z',
    due_day: '2026-12-23', due_time: '12:30', server_name: 'Jean', progress: 'prete', paid: true, accessible: true,
  }
  pointOfSale('/a-emporter', ['order.view', 'order.create'], {
    'GET /api/v1/pos/scheduled-orders @e1': [200, { today: '2026-12-23', orders: [row, { ...row, id: 'c2', number: 2, mode: 'en_chambre', room: '12', contact_name: '', contact_phone: '', accessible: false }] }],
    'POST /api/v1/pos/orders/c1/hand-over @e1': [200, orderRow],
  })
  expect(await screen.findByText('Chambre 12')).toBeTruthy()
  expect(screen.queryByRole('link', { name: 'Chambre 12' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Remettre au client : À emporter · Awa' }))
  await vi.waitFor(() => expect(sentTo('/hand-over')).toHaveLength(1))
})

test('une saisie faite pendant une coupure reste sur l\'appareil, puis part une seule fois', async () => {
  localStorage.clear()
  const replies: Record<string, Reply> = { ...taking, 'POST /api/v1/pos/orders/c1/lines @e1': [503, {}] }
  pointOfSale('/salle/c1', ['order.view', 'order.create'], replies)
  fireEvent.click(await screen.findByRole('button', { name: /^Poulet/ }))
  expect(await screen.findByText(/1 saisie est gardée/)).toBeTruthy()
  const kept = JSON.parse(localStorage.getItem('nodinno.order.c1') ?? '[]')
  expect(kept).toHaveLength(1)
  cleanup()

  // L'écran rechargé la renvoie avec le même identifiant.
  const line = { id: 'l1', item_id: 'i1', name: 'Poulet', quantity: 1, cancelled_quantity: 0, status: 'saisie', ticket_id: null, meal: '', inclusions: [], cancellations: [], unit_price: '12.50', amount: '12.50', options: [], guest: null, course: '', note: '', allergy: '', created_by_name: '' }
  pointOfSale('/salle/c1', ['order.view', 'order.create'], {
    ...taking, 'POST /api/v1/pos/orders/c1/lines @e1': [200, { ...orderRow, lines: [line], total: '12.50', version: 2 }],
  })
  expect(await screen.findByRole('button', { name: 'Un Poulet de plus' })).toBeTruthy()
  expect(JSON.parse(String(sentTo('/lines')[0][1]?.body)).operation_id).toBe(kept[0].operation_id)
  expect(localStorage.getItem('nodinno.order.c1')).toBeNull()
})

test('une option obligatoire se choisit avant l\'ajout', async () => {
  pointOfSale('/salle/c1', ['order.view', 'order.create'], { ...taking, 'POST /api/v1/pos/orders/c1/lines @e1': [200, { ...orderRow, version: 2 }] })
  fireEvent.click(await screen.findByRole('button', { name: /^Steak/ }))
  expect((await screen.findByRole('button', { name: 'À choisir : Cuisson' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Saignant' }))
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter' }))
  await vi.waitFor(() => expect(sentTo('/lines')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/lines')[0][1]?.body))).toMatchObject({ item_id: 'i2', option_ids: ['p1'], quantity: 1 })
  localStorage.clear()
})

test('une saisie en salle rafraîchit le plan, sans recharger le reste', async () => {
  const sockets: { onmessage?: (message: { data: string }) => void; close: () => void }[] = []
  vi.stubGlobal('WebSocket', class { onmessage = undefined; constructor() { sockets.push(this) } close() {} })
  pointOfSale('/salle', ['order.view'], taking)
  await screen.findByRole('button', { name: /Table 1/ })
  const reads = (end: string) => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith(end)).length
  const [service, outlets] = [reads('/service'), reads('/pos/outlets')]
  sockets[sockets.length - 1].onmessage?.({ data: JSON.stringify({ type: 'order.changed' }) })
  await vi.waitFor(() => expect(reads('/service')).toBe(service + 1))
  expect(reads('/pos/outlets')).toBe(outlets)
})

const people = { lock_seconds: 60, servers: [{ id: 'p1', name: 'Léa Kanza', approves: false }, { id: 'p2', name: 'Max Ilunga', approves: true }] }
const lea = { id: 'p1', name: 'Léa Kanza', token: 'jeton', permissions: ['order.view', 'order.create'], cancels_alone: false }
const lineRow = {
  id: 'l1', item_id: 'i1', name: 'Poulet', quantity: 2, cancelled_quantity: 0, status: 'saisie', ticket_id: null, meal: '', inclusions: [], cancellations: [], unit_price: '12.50',
  amount: '25.00', options: [], guest: null, course: '', note: '', allergy: '', created_by_name: '',
}
const sentRow = {
  ...orderRow, version: 3, total: '25.00', lines: [{ ...lineRow, status: 'envoyee', ticket_id: 'k1' }],
  tickets: [{ id: 'k1', number: 1, station_name: 'Cuisine', status: 'envoye', sent_at: new Date().toISOString(), ready_at: null }],
}
const type = (pin: string) => [...pin].forEach((digit) => fireEvent.click(screen.getAllByRole('button', { name: digit }).pop()!))

test('un serveur envoie, puis annule avec le code d\'un responsable', async () => {
  localStorage.setItem('nodinno.terminal.a.e1', 'cle')
  pointOfSale('/salle/c1', ['order.view'], {
    ...taking,
    'GET /api/v1/pos/terminals/current/servers @e1': [200, people],
    'GET /api/v1/me/context @e1': [200, {
      ...context(), menus: [menu('pos', ['menu.pos.floor', '/salle'], ['menu.pos.preparation', '/preparation'])],
      establishment: { id: 'e1', permissions: ['order.view', 'preparation.execute'], modules: { pos: 'actif' } },
    }],
    'GET /api/v1/pos/preparation-stations @e1': [200, []],
    'GET /api/v1/pos/preparation-tickets @e1': [200, []],
    'GET /api/v1/pos/orders/c1 @e1': [200, { ...orderRow, version: 2, total: '25.00', lines: [lineRow] }],
    'POST /api/v1/pos/terminals/current/pin-login @e1': [200, lea],
    'POST /api/v1/pos/terminals/current/lock @e1': [204, null],
    'POST /api/v1/pos/orders/c1/send @e1': [200, sentRow],
    'POST /api/v1/pos/order-lines/l1/cancel @e1': [200, { ...sentRow, version: 4 }],
  })
  // Verrouillé : le nom d'abord, puis le code (décision C7).
  fireEvent.click(await screen.findByRole('button', { name: 'Léa Kanza' }))
  type('2580')
  fireEvent.click(screen.getByRole('button', { name: 'Entrer' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Envoyer (2 articles)' }))
  expect(await screen.findByText(/Envoi 1 · Cuisine/)).toBeTruthy()
  const [, sent] = sentTo('/send')[0]
  expect(JSON.parse(String(sent?.body)).version).toBe(2)
  expect(sent?.headers).toMatchObject({ 'X-Terminal-Key': 'cle', 'X-Server-Token': 'jeton' })

  // Envoyée, la ligne ne se corrige plus.
  expect(screen.queryByRole('button', { name: 'Un Poulet de plus' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Annuler Poulet' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Erreur de saisie' }))
  fireEvent.click(screen.getByRole('button', { name: 'Un de moins' }))
  // Seul un responsable est proposé.
  expect(screen.queryByRole('option', { name: 'Léa Kanza' })).toBeNull()
  fireEvent.change(screen.getByLabelText('Responsable'), { target: { value: 'p2' } })
  type('9173')
  fireEvent.click(screen.getByRole('button', { name: 'Accorder' }))
  await vi.waitFor(() => expect(sentTo('/order-lines/l1/cancel')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/order-lines/l1/cancel')[0][1]?.body))).toEqual({
    version: 3, reason: 'Erreur de saisie', prepared: false, quantity: 1, approval: { pin_id: 'p2', pin: '9173' },
  })

  // Hors de la salle, c'est le compte connecté qui agit : le jeton du serveur ne suit pas.
  fireEvent.click(screen.getByRole('link', { name: 'Préparation' }))
  const stations = () => vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith('/preparation-stations'))
  await vi.waitFor(() => expect(stations()).toBeTruthy())
  expect(stations()?.[1]?.headers).toHaveProperty('X-Terminal-Key')
  expect(stations()?.[1]?.headers).not.toHaveProperty('X-Server-Token')
  await vi.waitFor(() => expect(sentTo('/current/lock')).toHaveLength(1))
  localStorage.clear()
})

test('l\'écran de préparation montre l\'allergie, l\'annulation, et avance l\'envoi', async () => {
  pointOfSale('/preparation', ['preparation.execute'], {
    'GET /api/v1/pos/preparation-stations @e1': [200, [{ id: 's1', name: 'Cuisine', status: 'actif', version: 1 }]],
    'GET /api/v1/pos/preparation-tickets @e1': [200, [{
      id: 'k1', number: 1, station_id: 's1', station_name: 'Cuisine', status: 'envoye', order_number: 4, outlet_name: 'Restaurant', mode: 'sur_place',
      table_number: '7', covers: 2, server_name: 'Léa Kanza', sent_at: new Date().toISOString(), ready_at: null,
      lines: [{
        id: 'l1', name: 'Poulet', short_name: 'Poulet', quantity: 2, guest: null, course: '', note: '', allergy: 'arachides',
        options: [{ name: 'Sans oignon', kind: 'retrait' }], unread: [{ id: 'x1', quantity: 1, reason: 'Erreur de saisie' }],
      }],
    }]],
    'POST /api/v1/pos/preparation-tickets/k1/acknowledge @e1': [204, null],
    'POST /api/v1/pos/preparation-tickets/k1/ready @e1': [204, null],
  })
  expect(await screen.findByRole('heading', { name: 'Table 7' })).toBeTruthy()
  expect(screen.getByText('ALLERGIE arachides (Poulet)')).toBeTruthy()
  expect(screen.getByRole('alert').textContent).toContain('Erreur de saisie')
  fireEvent.click(screen.getByRole('button', { name: "J'ai vu" }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/acknowledge')[0]?.[1]?.body))).toEqual({ cancellation_ids: ['x1'] }))
  const done = screen.getByRole('button', { name: 'Prêt' }) as HTMLButtonElement
  await vi.waitFor(() => expect(done.disabled).toBe(false))
  fireEvent.click(done)
  await vi.waitFor(() => expect(sentTo('/ready')).toHaveLength(1))
})

const eaten = {
  id: 'l1', item_id: 'i1', name: 'Poulet', quantity: 2, cancelled_quantity: 0, status: 'servie', ticket_id: null, meal: '', inclusions: [], cancellations: [], unit_price: '12.50',
  amount: '25.00', options: [], guest: null, course: '', note: '', allergy: '', created_by_name: '',
}
const fed = { ...orderRow, lines: [eaten], total: '25.00', version: 3 }
const openPart = { id: 'b1', rank: 1, guest: null, currency: 'USD', total: '25.0000', discount: '0.0000', discount_percent: null, discount_reason: '', status: 'ouverte', invoice_number: null, left_due: false, room: null, lines: [{ id: 'x1', line_id: 'l1', label: 'Poulet', quantity: '2.0000', total: '25.0000' }] }
const cashier = ['order.view', 'order.create', 'bill.view', 'bill.create', 'bill.settle']
const collecting = {
  register_name: 'Caisse 1', change_currencies: ['USD', 'CDF'],
  methods: [
    { id: 'm1', name: 'Espèces', kind: 'especes', currency: 'USD', rate: '1', due: '25.00', decimals: 2, needs_reference: false, needs_comment: false },
    { id: 'm2', name: 'Visa', kind: 'carte', currency: 'USD', rate: '1', due: '25.00', decimals: 2, needs_reference: true, needs_comment: false },
  ],
}
const settledBill = {
  id: 'b1', order_id: 'c1', order_number: 1, outlet_name: 'Restaurant', table_number: '1', currency: 'USD', total: '25.0000', status: 'reglee', invoice_number: 'FAC-1',
  customer_name: '', business_date: '2026-12-23', settled_at: '2026-12-23T12:00:00Z', left_due: false, reason: '', refunds: [], room_charge: null,
  lines: [{ id: 'x1', label: 'Poulet', quantity: '2.0000', total: '25.0000', credited: '0' }],
  payments: [{ method_name: 'Espèces', kind: 'especes', amount: '15.00', currency: 'USD', reference: '', tendered: '20.00', change: '5.00', change_currency: 'USD' }],
}

test('une addition se règle en deux moyens, et la monnaie reste affichée une fois la table libre', async () => {
  const replies: Record<string, Reply> = {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, fed],
    'POST /api/v1/pos/orders/c1/bills @e1': [200, { ...fed, bills: [openPart], version: 4 }],
    'GET /api/v1/pos/bills/b1/collection @e1': [200, collecting],
    'POST /api/v1/pos/bills/b1/settle @e1': [200, settledBill],
  }
  pointOfSale('/salle/c1', cashier, replies)
  fireEvent.click(await screen.findByRole('button', { name: 'Encaisser' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Visa (USD)' }))
  expect((screen.getByLabelText('Montant (USD)') as HTMLInputElement).value).toBe('25,00')
  fireEvent.change(screen.getByLabelText('Montant (USD)'), { target: { value: '10' } })
  fireEvent.change(screen.getByLabelText('Référence du paiement'), { target: { value: 'A-77' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter ce paiement' }))
  expect((screen.getByLabelText('Montant (USD)') as HTMLInputElement).value).toBe('15,00')
  fireEvent.change(screen.getByLabelText('Le client donne (USD)'), { target: { value: '20' } })
  replies['GET /api/v1/pos/orders/c1 @e1'] = [200, { ...fed, status: 'cloturee', bills: [{ ...openPart, status: 'reglee', invoice_number: 'FAC-1' }], version: 5 }]
  fireEvent.click(screen.getByRole('button', { name: /^Encaisser 15/ }))
  expect(await screen.findByText(/^Rendez 5/)).toBeTruthy()
  const init = sentTo('/settle')[0][1]
  expect(JSON.parse(String(init?.body))).toEqual({
    customer_id: null,
    payments: [
      { method_id: 'm2', reference: 'A-77', comment: '', amount: '10' },
      { method_id: 'm1', reference: '', comment: '', tendered: '20', change_currency: 'USD' },
    ],
  })
  expect((init!.headers as Record<string, string>)['Idempotency-Key']).toBeTruthy()
})

test('un partage par article coupe une quantité, et le serveur qui n\'encaisse pas ne voit que la note', async () => {
  pointOfSale('/salle/c1', ['order.view', 'order.create', 'bill.view', 'bill.create'], {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, fed],
    'POST /api/v1/pos/orders/c1/bills @e1': [200, { ...fed, bills: [openPart], version: 4 }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Partager' }))
  expect(screen.queryByRole('button', { name: 'Encaisser' })).toBeNull()
  fireEvent.click(await screen.findByRole('button', { name: 'Par article' }))
  fireEvent.click(screen.getByRole('button', { name: 'Mettre un Poulet dans cette part' }))
  fireEvent.click(screen.getByRole('button', { name: 'Mettre un demi Poulet dans cette part' }))
  fireEvent.click(screen.getByRole('button', { name: "Partager l'addition" }))
  expect(await screen.findByRole('button', { name: 'Imprimer la note de la part 1' })).toBeTruthy()
  expect(JSON.parse(String(sentTo('/bills')[0][1]?.body))).toEqual({ version: 3, mode: 'article', parts: [[{ line_id: 'l1', quantity: '1.5000' }]] })
})

test('un responsable rembourse un plat, sans retour en stock par défaut', async () => {
  const row = { id: 'b1', order_number: 1, outlet_name: 'Restaurant', currency: 'USD', total: '25.00', invoice_number: 'FAC-1', customer_name: '', business_date: '2026-12-23', settled_at: '2026-12-23T12:00:00Z', left_due: false, refunded: false, room: null, status: 'reglee' }
  pointOfSale('/additions', ['bill.view', 'bill.refund'], {
    'GET /api/v1/pos/bills?q= @e1': [200, [row]],
    'GET /api/v1/pos/bills/b1 @e1': [200, settledBill],
    'POST /api/v1/pos/bills/b1/refund @e1': [200, { bill: settledBill, pending_approval: true }],
  })
  fireEvent.click(await screen.findByRole('button', { name: /^FAC-1/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Rembourser' }))
  fireEvent.click(screen.getByRole('button', { name: 'Un Poulet de moins' }))
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'Plat froid' } })
  fireEvent.click(screen.getByRole('button', { name: "Émettre l'avoir" }))
  expect(await screen.findByText(/attend l'accord d'un autre responsable/)).toBeTruthy()
  expect(JSON.parse(String(sentTo('/refund')[0][1]?.body))).toEqual({ reason: 'Plat froid', give_back: true, restock: false, lines: [{ line_id: 'x1', quantity: '1.0000' }] })
})

const guestStay = {
  stay_id: 'y1', room: '101', names: 'Paul Ilunga', arrival: '2026-12-22', departure: '2026-12-24', refusal: '',
  meals: [{ meal: 'petit_dejeuner', total: 2, left: 1 }],
}

test('une addition va sur la chambre après vérification du nom, et un séjour bloqué est refusé', async () => {
  const charged = { ...settledBill, invoice_number: null, payments: [], room_charge: { room: '101', guest: 'Paul Ilunga', hotel_date: '2026-12-23', reversed_at: null, reversal_reason: '' } }
  const asked = { ...fed, hotel_name: 'Hôtel du Fleuve' }
  pointOfSale('/salle/c1', [...cashier, 'bill.charge_to_room'], {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, asked],
    'POST /api/v1/pos/orders/c1/bills @e1': [200, { ...asked, bills: [openPart], version: 4 }],
    'GET /api/v1/pos/stays?q=101 @e1': [200, [guestStay]],
    'GET /api/v1/pos/stays?q=102 @e1': [200, [{ ...guestStay, stay_id: 'y2', room: '102', refusal: 'PLAFOND_ATTEINT' }]],
    'POST /api/v1/pos/bills/b1/charge-to-room @e1': [200, charged],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Sur la chambre' }))
  const search = await screen.findByLabelText('Numéro de chambre ou nom du client (Hôtel du Fleuve)')
  fireEvent.change(search, { target: { value: '102' } })
  fireEvent.click(await screen.findByRole('button', { name: /Chambre 102/ }))
  expect((await screen.findByRole('alert')).textContent).toContain('ne peut plus rien mettre')
  expect((screen.getByRole('button', { name: /sur la chambre 102/ }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Changer' }))
  fireEvent.change(await screen.findByLabelText(/Numéro de chambre/), { target: { value: '101' } })
  fireEvent.click(await screen.findByRole('button', { name: /Chambre 101/ }))
  expect(screen.getByText(/Demandez son nom/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /sur la chambre 101/ }))
  expect(await screen.findByRole('button', { name: 'Imprimer le bon' })).toBeTruthy()
  const init = sentTo('/charge-to-room')[0][1]
  expect(JSON.parse(String(init?.body))).toEqual({ stay_id: 'y1' })
  expect((init!.headers as Record<string, string>)['Idempotency-Key']).toBeTruthy()
})

test('un repas compris se coche dans la limite des droits, puis la commande se termine sans argent', async () => {
  const buffet = { ...eaten, name: 'Buffet', meal: 'petit_dejeuner' }
  const asked = { ...fed, hotel_name: 'Hôtel du Fleuve', lines: [buffet] }
  const free = { ...asked, lines: [{ ...buffet, quantity: 1, amount: '0.00', inclusions: [{ id: 'n1', quantity: 1, meal: 'petit_dejeuner', room: '101', guest: 'Paul Ilunga' }] }], total: '0.00', version: 4 }
  pointOfSale('/salle/c1', [...cashier, 'bill.charge_to_room'], {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, asked],
    'GET /api/v1/pos/stays?q=ilu @e1': [200, [guestStay]],
    'POST /api/v1/pos/orders/c1/inclusions @e1': [200, free],
    'POST /api/v1/pos/orders/c1/finish @e1': [200, { ...free, status: 'cloturee', version: 5 }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Compris dans le séjour' }))
  fireEvent.change(await screen.findByLabelText(/Numéro de chambre/), { target: { value: 'ilu' } })
  fireEvent.click(await screen.findByRole('button', { name: /Paul Ilunga/ }))
  expect(screen.getByText('Petit-déjeuner : reste 1 sur 2')).toBeTruthy()
  const more = screen.getByRole('button', { name: 'Un Buffet compris de plus' }) as HTMLButtonElement
  fireEvent.click(more)
  // Deux buffets servis, un seul droit restant.
  expect(more.disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Ne pas faire payer' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Terminer la commande' }))
  await vi.waitFor(() => expect(sentTo('/finish')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/inclusions')[0][1]?.body))).toEqual({ version: 3, stay_id: 'y1', items: [{ line_id: 'l1', quantity: 1 }] })
})

test('un responsable annule une imputation avec un motif', async () => {
  const room = { room: '101', guest: 'Paul Ilunga', hotel_date: '2026-12-23', reversed_at: null, reversal_reason: '' }
  const row = { id: 'b1', order_number: 1, outlet_name: 'Restaurant', currency: 'USD', total: '25.00', invoice_number: null, customer_name: '', business_date: '2026-12-23', settled_at: '2026-12-23T12:00:00Z', left_due: false, refunded: false, room: '101', status: 'reglee' }
  pointOfSale('/additions', ['bill.view', 'bill.refund'], {
    'GET /api/v1/pos/bills?q= @e1': [200, [row]],
    'GET /api/v1/pos/bills/b1 @e1': [200, { ...settledBill, invoice_number: null, payments: [], room_charge: room }],
    'POST /api/v1/pos/bills/b1/reverse-room-charge @e1': [200, fed],
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Chambre 101/ }))
  fireEvent.click(await screen.findByRole('button', { name: "Annuler l'imputation" }))
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'Mauvaise chambre' } })
  fireEvent.click(screen.getAllByRole('button', { name: "Annuler l'imputation" })[1])
  expect(await screen.findByText(/de nouveau à payer/)).toBeTruthy()
  expect(JSON.parse(String(sentTo('/reverse-room-charge')[0][1]?.body))).toEqual({ reason: 'Mauvaise chambre' })
})

test('une part à zéro demande un motif, puis l\'accord d\'un responsable', async () => {
  const free = { ...openPart, total: '0.0000' }
  pointOfSale('/salle/c1', cashier, {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, { ...fed, bills: [free] }],
    'GET /api/v1/pos/bills/b1/collection @e1': [200, collecting],
    'POST /api/v1/pos/bills/b1/settle @e1': [409, { code: 'ACCORD_REQUIS', message: 'Accord requis.' }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Encaisser la part 1' }))
  fireEvent.change(await screen.findByLabelText('Motif'), { target: { value: 'Repas du personnel' } })
  fireEvent.click(screen.getByRole('button', { name: 'Clore cette part' }))
  expect(await screen.findByText(/L'accord d'un responsable est nécessaire/)).toBeTruthy()
  expect(JSON.parse(String(sentTo('/settle')[0][1]?.body))).toEqual({ reason: 'Repas du personnel', customer_id: null, payments: [] })
})

test('un pourboire s\'ajoute au paiement et réduit la monnaie', async () => {
  pointOfSale('/salle/c1', cashier, {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, { ...fed, bills: [openPart] }],
    'GET /api/v1/pos/bills/b1/collection @e1': [200, collecting],
    'POST /api/v1/pos/bills/b1/settle @e1': [200, settledBill],
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Encaisser/ }))
  fireEvent.change(await screen.findByLabelText('Pourboire en plus (USD)'), { target: { value: '2,50' } })
  fireEvent.change(screen.getByLabelText('Le client donne (USD)'), { target: { value: '30' } })
  expect(screen.getByText(/^À rendre : environ 2,50/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /^Encaisser 27,50/ }))
  await vi.waitFor(() => expect(sentTo('/settle')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/settle')[0][1]?.body)).payments).toEqual([
    { method_id: 'm1', reference: '', comment: '', tip: '2.50', tendered: '30', change_currency: 'USD' },
  ])
})

test('une commande passe à une autre caisse ouverte', async () => {
  pointOfSale('/salle/c1', [...cashier, 'order.transfer'], {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, fed],
    'GET /api/v1/pos/outlets/o1/service @e1': [200, { ...serviceState, sessions: [...serviceState.sessions, { id: 's2', register_name: 'Caisse 2', mine: true }] }],
    'POST /api/v1/pos/orders/c1/transfer @e1': [200, { ...fed, session_id: 's2', register_name: 'Caisse 2', version: 4 }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Passer à une autre caisse' }))
  expect(screen.getByText('Caisse actuelle : Caisse 1')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Passer la commande' }))
  await vi.waitFor(() => expect(sentTo('/transfer')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/transfer')[0][1]?.body))).toEqual({ version: 3, session_id: 's2' })
})

test('la caisse montre les commandes à passer avant de fermer', async () => {
  pointOfSale('/caisse', ['cash.use', 'order.view', 'order.transfer', 'bill.view'], {
    'GET /api/v1/socle/cash-sessions/current @e1': [200, {
      id: 's1', status: 'ouverte', register_code: 'C1', register_name: 'Caisse 1', opened_at: '2026-12-23T08:00:00Z', blind: true,
      counts: [{ currency: 'USD', opening_float: '0', expected: null, counted: null, difference: null, denominations: [], faces: [] }], movements: [], other_methods: [],
    }],
    'GET /api/v1/socle/cash-sessions?status=fermee,validee @e1': [200, [
      { id: 's0', register_code: 'C1', cashier: 'Léa Kanza', opened_at: '2026-12-22T08:00:00Z', status: 'fermee', has_difference: false, forgotten: false },
    ]],
    'GET /api/v1/pos/cash-sessions/s1/orders @e1': [200, {
      orders: [{ id: 'c1', number: 1, outlet_name: 'Restaurant', table_number: '1', server_name: 'Léa Kanza', opened_at: '2026-12-23T12:00:00Z', currency: 'USD', total: '25.00' }],
      targets: [{ id: 's2', register_name: 'Caisse 2', cashier: 'Max Ilunga' }],
    }],
    'POST /api/v1/pos/cash-sessions/s1/transfer @e1': [200, { count: 1 }],
  })
  expect(await screen.findByText('1 commande encore ouverte')).toBeTruthy()
  expect(screen.getByRole('link', { name: 'Ventes de la caisse' }).getAttribute('href')).toBe('/rapports-de-vente/caisse/s0')
  fireEvent.click(screen.getByRole('button', { name: 'Tout passer à cette caisse' }))
  await vi.waitFor(() => expect(sentTo('/transfer')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/transfer')[0][1]?.body))).toEqual({ session_id: 's2' })
})

const salesReport = {
  establishment: 'Hôtel', start: '2026-12-23', end: '2026-12-23', outlet: '', service: '', session: null,
  sales: [{
    currency: 'USD', bills: 3, orders: 2, covers: 4, average: '17.00', total_ht: '29.31', taxes: [{ name: 'TVA', amount: '4.69' }], total: '34.00', refunded: '15.50', room_reversed: '0.00', net: '18.50',
    families: [{ name: 'Plats', quantity: '5', total_ht: '29.31', total: '34.00' }], items: [{ name: 'Poulet', family: 'Plats', quantity: '2', total_ht: '21.55', total: '25.00' }],
    servers: [{ name: 'Léa Kanza', orders: 2, covers: 4, total: '34.00', average: '17.00' }],
  }],
  payments: [{ method: 'Espèces', currency: 'USD', count: 3, amount: '34.00', tips: '1.00' }], tips: [{ server: 'Léa Kanza', currency: 'USD', amount: '1.00' }],
  discounts: [{ at: '2026-12-23T13:05', order: 4, outlet: 'Restaurant', kind: 'offert', item: 'Primus', quantity: 1, percent: null, currency: 'USD', amount: '3.00', reason: 'Client fidèle', by: 'Léa', approved_by: 'Max' }],
  unpaid: [], cash: [], refunds: [], included: [{ meal: 'Petit-déjeuner', item: 'Buffet', quantity: 2, currency: 'USD', value: '20.00' }],
  events: [], rooms: [{ at: '2026-12-23T13:00:00+01:00', order: 4, outlet: 'Restaurant', room: '101', guest: 'Paul Ilunga', currency: 'USD', amount: '-12.50', reversed: true, reason: 'Mauvaise chambre', by: 'Max' }],
  cancellations: [{ at: '2026-12-23T13:05+01:00', order: 1, outlet: 'Restaurant', item: 'Poulet', quantity: 1, currency: 'USD', amount: '12.50', prepared: true, reason: 'Erreur', by: 'Léa Kanza', approved_by: 'Max Ilunga' }],
}

test('le rapport des ventes se lit par jour, puis pour un service', async () => {
  const days = '/api/v1/pos/reports/days?from=2026-12-23&to=2026-12-23'
  pointOfSale('/rapports-de-vente', ['pos_report.view'], {
    'GET /api/v1/pos/reports @e1': [200, { today: '2026-12-23', outlets: [{ id: 'o1', name: 'Restaurant', services: ['Déjeuner'] }], sessions: [] }],
    [`GET ${days} @e1`]: [200, salesReport],
    [`GET ${days}&outlet=o1 @e1`]: [200, salesReport],
    [`GET ${days}&outlet=o1&service=D%C3%A9jeuner @e1`]: [200, { ...salesReport, sales: [], payments: [], tips: [], cancellations: [] }],
  })
  const sales = await screen.findByRole('region', { name: 'Ventes en USD' })
  expect(sales.textContent).toMatch(/Net18,50/)
  expect(screen.getByRole('region', { name: 'Remises et offerts, hors ventes' }).textContent).toMatch(/1 × Primus Offert.*Léa, accord de Max3,00/)
  // L'heure est celle de l'hôtel, quel que soit le fuseau de l'appareil.
  expect(screen.getByRole('region', { name: 'Annulations' }).textContent).toMatch(/23\/12\/2026 13:05.*accord de Max Ilunga/)
  // Un bloc vide ne s'affiche pas.
  expect(screen.queryByRole('region', { name: 'Remboursements' })).toBeNull()
  fireEvent.change(screen.getByLabelText('Point de vente'), { target: { value: 'o1' } })
  fireEvent.change(await screen.findByLabelText('Service'), { target: { value: 'Déjeuner' } })
  expect(await screen.findByText('Aucune vente réglée.')).toBeTruthy()
})

const lunch = {
  ...dish, id: 'i9', name: 'Menu du midi', price: '20', current_price: '18', blockers: [], is_menu: true,
  steps: [
    { id: 'st1', name: 'Plat', course: 'plat', choices: [
      { item_id: 'i1', name: 'Poulet', supplement: '0', group_ids: [], sold_out: false },
      { item_id: 'i2', name: 'Steak', supplement: '3', group_ids: ['g1'], sold_out: false }] },
    { id: 'st2', name: 'Boisson', course: '', choices: [{ item_id: 'i3', name: 'Primus', supplement: '0', group_ids: [], sold_out: false }] },
  ],
}

test('un menu se compose étape par étape, options comprises', async () => {
  const sale = taking['GET /api/v1/pos/outlets/o1/sale-menu @e1'][1] as { items: object[] }
  pointOfSale('/salle/c1', ['order.view', 'order.create'], {
    ...taking,
    'GET /api/v1/pos/outlets/o1/sale-menu @e1': [200, { ...sale, items: [...sale.items, lunch] }],
    'POST /api/v1/pos/orders/c1/menus @e1': [200, { ...orderRow, version: 2 }],
  })
  // Le prix du moment, pas celui de la carte.
  const button = await screen.findByRole('button', { name: /Menu du midi/ })
  expect(button.textContent).toContain('18,00')
  fireEvent.click(button)
  const sheet = within(await screen.findByRole('dialog', { name: 'Menu du midi' }))
  expect((sheet.getByRole('button', { name: 'À choisir : Plat' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(sheet.getByRole('button', { name: /Steak/ }))
  expect(sheet.getByRole('button', { name: 'À choisir : Cuisson' })).toBeTruthy()
  fireEvent.click(sheet.getByRole('button', { name: 'À point' }))
  fireEvent.click(sheet.getByRole('button', { name: 'Ajouter' }))
  await vi.waitFor(() => expect(sentTo('/orders/c1/menus')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/orders/c1/menus')[0][1]?.body))).toMatchObject({
    item_id: 'i9', quantity: 1, choices: [{ step_id: 'st1', item_id: 'i2', option_ids: ['p2'] }, { step_id: 'st2', item_id: 'i3', option_ids: [] }],
  })
  localStorage.clear()
})

test("une remise au-delà du plafond demande l'accord d'un responsable", async () => {
  const granted = { id: 'd1', kind: 'remise', quantity: 2, percent: '10.0000', reason: 'Client fidèle', requested_by_name: 'Jean', approved_by_name: 'Max Ilunga' }
  const reduced = { ...fed, version: 4, total: '22.50', lines: [{ ...eaten, amount: '22.50', reduction: '2.50', discount: granted }] }
  const replies: Record<string, Reply> = {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, fed],
    'GET /api/v1/pos/terminals/current/servers @e1': [200, { lock_seconds: 60, servers: [
      { id: 'p2', name: 'Max Ilunga', approves: true, discounts: true, offers: true }, { id: 'p3', name: 'Ada Kasa', approves: true, discounts: false, offers: false }] }],
    'POST /api/v1/pos/terminals/current/pin-login @e1': [200, { ...lea, permissions: cashier }],
    'POST /api/v1/pos/order-lines/l1/discount @e1': [403, { code: 'ACCORD_REQUIS', message: 'Accord nécessaire.' }],
    'POST /api/v1/pos/discounts/d1/withdraw @e1': [200, { ...fed, version: 5 }],
  }
  localStorage.setItem('nodinno.terminal.a.e1', 'cle')
  const live = pointOfSale('/salle/c1', cashier, replies)
  fireEvent.click(await screen.findByRole('button', { name: 'Max Ilunga' }))
  type('9173')
  fireEvent.click(screen.getByRole('button', { name: 'Entrer' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Remise : Poulet' }))
  const sheet = within(await screen.findByRole('dialog', { name: 'Remise : Poulet' }))
  fireEvent.click(sheet.getByRole('button', { name: '10 %' }))
  fireEvent.click(sheet.getByRole('button', { name: 'Client fidèle' }))
  fireEvent.click(sheet.getByRole('button', { name: 'Appliquer la remise' }))
  fireEvent.change(await sheet.findByLabelText('Responsable'), { target: { value: 'p2' } })
  // Annuler n'est pas remiser : seuls ceux qui le peuvent sont proposés.
  expect(sheet.queryByRole('option', { name: 'Ada Kasa' })).toBeNull()
  const calls = sentTo('/order-lines/l1/discount').length
  live['POST /api/v1/pos/order-lines/l1/discount @e1'] = [200, reduced]
  live['GET /api/v1/pos/orders/c1 @e1'] = [200, reduced]
  for (const digit of '9173') fireEvent.click(sheet.getByRole('button', { name: digit }))
  fireEvent.click(sheet.getByRole('button', { name: 'Accorder' }))
  expect((await screen.findByText(/Remise 10 % : Client fidèle/)).textContent).toContain('Accord : Max Ilunga.')
  const sent = sentTo('/order-lines/l1/discount')
  expect(sent).toHaveLength(calls + 1)
  expect(JSON.parse(String(sent[calls][1]?.body))).toEqual({ version: 3, reason: 'Client fidèle', percent: '10', approval: { pin_id: 'p2', pin: '9173' } })
  // Remisée, la ligne ne se remise pas deux fois ; elle retrouve son prix d'un geste.
  expect(screen.queryByRole('button', { name: 'Remise : Poulet' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Retirer la remise de Poulet' }))
  await vi.waitFor(() => expect(sentTo('/discounts/d1/withdraw')).toHaveLength(1))
  localStorage.clear()
})

test('fusionner mène à la commande qui reçoit, et l’ancienne y renvoie', async () => {
  const other = { ...serviceState.orders[0], accessible: true }
  pointOfSale('/salle/c1', ['order.view', 'order.create', 'order.transfer'], {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, fed],
    'GET /api/v1/pos/outlets/o1/service @e1': [200, { ...serviceState, orders: [other, { ...other, id: 'c1', table_id: 't1' }] }],
    'GET /api/v1/pos/orders/c9 @e1': [200, { ...orderRow, id: 'c9', number: 9, status: 'fusionnee', merged_into_id: 'c4', merged_into_number: 4 }],
    'POST /api/v1/pos/orders/c1/merge @e1': [200, { ...fed, id: 'c9', number: 9 }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Déplacer' }))
  const sheet = within(await screen.findByRole('dialog', { name: 'Déplacer' }))
  expect(sheet.getByText('Aucune table libre.')).toBeTruthy()
  fireEvent.click(sheet.getByRole('button', { name: 'Fusionner' }))
  fireEvent.change(sheet.getByLabelText('Commande qui reçoit'), { target: { value: 'c9' } })
  fireEvent.click(sheet.getByRole('button', { name: 'Fusionner les commandes' }))
  await vi.waitFor(() => expect(sentTo('/orders/c1/merge')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/orders/c1/merge')[0][1]?.body))).toEqual({ version: 3, target_id: 'c9' })
  expect((await screen.findByRole('link', { name: 'Fusionnée avec la commande n° 4' })).getAttribute('href')).toContain('/salle/c4')
})

test('un menu se crée avec ses étapes et un prix à certaines heures', async () => {
  const chicken = { ...dish, price: '12.50', current_price: '12.50', blockers: [], untaxed: false }
  pointOfSale('/carte', ['menu_item.view', 'menu_item.edit'], {
    'GET /api/v1/pos/menu-items @e1': [200, [chicken]],
    'GET /api/v1/pos/categories @e1': [200, [{ id: 'c1', name: 'Plats', translations: {}, color: '#c2410c', sales_family: 'restauration', station_id: null, station_name: null, display_order: 0, status: 'actif', version: 1 }]],
    'GET /api/v1/pos/stations @e1': [200, []], 'GET /api/v1/pos/outlets @e1': [200, []], 'GET /api/v1/pos/option-groups @e1': [200, []],
    'POST /api/v1/pos/menu-items @e1': [201, lunch],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Nouveau menu composé' }))
  fireEvent.change(await screen.findByLabelText('Nom'), { target: { value: 'Menu du midi' } })
  fireEvent.change(screen.getByLabelText('Famille'), { target: { value: 'c1' } })
  fireEvent.change(screen.getByLabelText('Prix taxes comprises (USD)'), { target: { value: '20' } })
  expect(screen.queryByLabelText('Préparation')).toBeNull()
  fireEvent.change(screen.getByRole('textbox', { name: 'Étape 1' }), { target: { value: 'Plat' } })
  fireEvent.change(screen.getByLabelText('Ajouter un article au choix'), { target: { value: 'i1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter un prix' }))
  fireEvent.change(screen.getByLabelText('Prix 1'), { target: { value: '17,5' } })
  fireEvent.click(screen.getByRole('button', { name: 'Créer' }))
  await vi.waitFor(() => expect(sentTo('/pos/menu-items')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/pos/menu-items')[0][1]?.body))).toMatchObject({
    is_menu: true, price: '20', steps: [{ name: 'Plat', course: '', choices: [{ item_id: 'i1', supplement: '0' }] }],
    price_rules: [{ outlet_id: null, days: [1, 2, 3, 4, 5, 6, 7], start: '17:00', end: '19:00', price: '17.5' }],
  })
})

const offlineKit = {
  person_id: 'u1', person_name: 'Jean Martin', terminal_name: 'Tablette 1', reference_prefix: 'P-AB12', max_hours: 12, currency: 'USD', prices_include_tax: true,
  service: { ...serviceState, sessions: [{ id: 's1', register_name: 'Caisse 1', mine: true }] }, menu: taking['GET /api/v1/pos/outlets/o1/sale-menu @e1'][1],
  cash: { session_id: 's1', register_name: 'Caisse 1', change_currencies: ['USD'], methods: [{ id: 'm1', name: 'Espèces', currency: 'USD', rate: '1', decimals: 2 }] },
}

test('sans réseau, une table s\'ouvre, se sert et s\'encaisse, puis tout part', async () => {
  localStorage.setItem('nodinno.terminal.a.e1', 'cle')
  pointOfSale('/salle', ['order.view', 'order.create', 'bill.create', 'bill.settle', 'order.transfer'], {
    ...taking, 'GET /api/v1/pos/sync/bootstrap @e1': [200, offlineKit], 'GET /api/v1/pos/terminals/current @e1': [200, { id: 'T1', outlet_id: 'o1' }],
  })
  await screen.findByRole('button', { name: /^Table 1/ })
  await vi.waitFor(() => expect(localStorage.getItem('nodinno.offline.a.e1.carte')).toBeTruthy())
  const online = vi.mocked(fetch).getMockImplementation()!
  vi.mocked(fetch).mockImplementation(async () => { throw new TypeError('Failed to fetch') })
  fireEvent(window, new Event('offline'))
  expect(await screen.findByText('Hors ligne')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /^Table 1/ }))
  fireEvent.click(await screen.findByRole('button', { name: '2 couverts' }))
  expect(await screen.findByRole('heading', { name: 'Table 1 · numéro à venir' })).toBeTruthy()
  fireEvent.click(await screen.findByRole('button', { name: /^Poulet/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Envoyer (1 article)' }))
  expect(await screen.findByText(/annoncez ou portez ce bon/)).toBeTruthy()
  // Ce qui attend le réseau n'est pas proposé.
  for (const name of ['Partager', 'Remise sur Poulet', 'Annuler Poulet', 'Changer de caisse']) expect(screen.queryByRole('button', { name })).toBeNull()
  fireEvent.click(await screen.findByRole('button', { name: 'Encaisser en espèces' }))
  fireEvent.change(screen.getByLabelText(/^Le client donne/), { target: { value: '20' } })
  fireEvent.click(screen.getByRole('button', { name: /^Encaisser 12,50/ }))
  // Le reçu s'ouvre de lui-même, avec la monnaie à rendre.
  expect(await screen.findByRole('button', { name: /^Reçu provisoire P-AB12-\d{4}-01$/ })).toBeTruthy()
  const receipt = await screen.findByRole('dialog', { name: 'Reçu provisoire' })
  expect(within(receipt).getByText(/n'est pas une facture/)).toBeTruthy()
  expect(within(receipt).getByText('Monnaie rendue').parentElement?.textContent).toMatch(/7,50/)
  expect(screen.getByText('4 opérations en attente d\'envoi')).toBeTruthy()

  vi.mocked(fetch).mockImplementation(async (url, init) => {
    if (!String(url).endsWith('/sync/operations')) return online(url, init)
    const { operations } = JSON.parse(String(init?.body)) as { operations: { operation_id: string; order_ref: string; kind: string }[] }
    return Response.json(operations.map((op) => ({ ...op, order_id: 'c1', status: op.kind === 'encaisser' ? 'bloquee' : 'appliquee', invoice_number: null })))
  })
  fireEvent(window, new Event('online'))
  // La commande a pris son identifiant et son numéro ; l'opération bloquée se dit.
  expect(await screen.findByRole('heading', { name: 'Table 1 · n° 1' })).toBeTruthy()
  expect(screen.queryByText('Hors ligne')).toBeNull()
  expect(screen.getByText(/1 opération n'a pas pu être appliquée/)).toBeTruthy()
  localStorage.clear()
  useOffline.setState({ place: null, blocked: 0, shared: null, people: {}, aliases: {}, opened: [], orders: {} })
})

test('un responsable traite ce que la synchronisation a laissé', async () => {
  const conflict = {
    id: 'x1', kind: 'encaisser', status: 'bloquee', terminal_name: 'Tablette 1', author_name: 'Léa Kanza', entered_at: new Date().toISOString(), received_at: new Date().toISOString(),
    order_ref: 'c1', order_id: 'c1', order_number: 4, place: 'Table 1', summary: '12,50 USD', refusal_code: 'MONTANT_DIFFERENT', refusal_message: "Reçu 12.50 USD, mais l'addition est de 15.50 USD.", notices: [],
  }
  pointOfSale('/synchronisation', ['sync_conflict.resolve'], {
    'GET /api/v1/pos/sync/conflicts @e1': [200, [{ ...conflict, id: 'x0', kind: 'ouvrir', status: 'appliquee', refusal_message: '', notices: [{ kind: 'table_occupee', detail: '1' }] }, conflict]],
    'POST /api/v1/pos/sync/conflicts/x0/resolve @e1': [200, conflict], 'POST /api/v1/pos/sync/conflicts/x1/resolve @e1': [200, conflict],
  })
  expect(await screen.findByText(/l'addition est de 15.50 USD/)).toBeTruthy()
  expect(screen.getByText(/La table 1 avait déjà une commande/)).toBeTruthy()
  // Une seule carte pour la commande, avec le lien pour la fusionner.
  expect(screen.getAllByRole('link', { name: 'Voir la commande' })).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'Pris en compte' }))
  await vi.waitFor(() => expect(sentTo('/x0/resolve')).toHaveLength(1))
  fireEvent.click(screen.getByRole('button', { name: 'Écarter' }))
  expect(screen.getByText(/qu'après l'avoir réencaissé ou rendu/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'Rendu au client' } })
  fireEvent.click(screen.getByRole('button', { name: 'Écarter' }))
  await vi.waitFor(() => expect(sentTo('/x1/resolve')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/x1/resolve')[0][1]?.body))).toEqual({ action: 'ecarter', reason: 'Rendu au client' })
})

test('révoquer un terminal qui n\'a pas tout envoyé demande un motif', async () => {
  const row = { id: 'T1', name: 'Tablette 1', outlet_id: 'o1', outlet_name: 'Restaurant', register_id: null, register_name: null, status: 'actif', last_seen_at: null, pending_operations: 3, version: 1 }
  const replies = pointOfSale('/terminaux', ['pos_config.manage'], {
    'GET /api/v1/pos/outlets @e1': [200, [outletRow]], 'GET /api/v1/pos/terminals @e1': [200, [row]],
    'POST /api/v1/pos/terminals/T1/revoke @e1': [409, { code: 'FILE_NON_VIDE', message: 'Trois opérations attendent.' }],
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  expect(await screen.findByText('3 opérations en attente d\'envoi')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Révoquer' }))
  fireEvent.change(await screen.findByLabelText('Motif'), { target: { value: 'Tablette volée' } })
  replies['POST /api/v1/pos/terminals/T1/revoke @e1'] = [200, { ...row, status: 'revoque' }]
  fireEvent.click(screen.getByRole('button', { name: 'Révoquer et abandonner ces opérations' }))
  await vi.waitFor(() => expect(sentTo('/T1/revoke')).toHaveLength(2))
  expect(JSON.parse(String(sentTo('/T1/revoke')[1][1]?.body))).toEqual({ reason: 'Tablette volée' })
})

const rice = {
  id: 's1', code: 'RIZ', name: 'Riz', family: 'Épicerie', unit: 'kg', purchase_unit: 'Sac', purchase_factor: '25.000000', alert_threshold: '5.000000', average_cost: '2.000000',
  quantity: '4.500000', value: '9.00', low: true, levels: [{ warehouse_id: 'w1', warehouse_name: 'Réserve', quantity: '4.500000' }], status: 'actif', version: 3,
}
const stores = [
  { id: 'w1', name: 'Réserve', location: '', is_default: true, status: 'actif', version: 1 },
  { id: 'w2', name: 'Cuisine', location: '', is_default: false, status: 'actif', version: 1 },
]
const sold = {
  id: 'm1', kind: 'vente', item_id: 's1', item_name: 'Riz', unit: 'kg', warehouse_id: 'w1', warehouse_name: 'Réserve', quantity: '-0.500000', unit_cost: '2.000000', value: '-1.00',
  batches: [], balance: '0.000000', shortage: '0.250000', reason: 'Commande n° 4', reference: '', created_at: '2026-12-23T12:00:00Z', by: null, reverses_id: null, reversed: false, reversible: false,
}

test('le stock montre ce qui manque, et un article se crée avec son achat au sac', async () => {
  pointOfSale('/stock', ['stock_item.view', 'stock_item.edit', 'stock_movement.create'], {
    'GET /api/v1/inventory/items @e1': [200, { currency: 'USD', value: '9.00', items: [rice, { ...rice, id: 's2', code: 'SEL', name: 'Sel', low: false }] }],
    'POST /api/v1/inventory/items @e1': [201, rice],
  })
  expect(await screen.findByText('Stock bas')).toBeTruthy()
  expect(screen.getByText(/Valeur du stock : 9,00/)).toBeTruthy()
  fireEvent.click(screen.getByLabelText('Seulement le stock bas'))
  expect(screen.queryByText('Sel')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Nouvel article' }))
  const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
  fill('Code', 'HUI')
  fill('Nom', 'Huile')
  fill('Unité', 'l')
  fill('Unité d’achat (facultatif)', 'Bidon')
  fill('Bidon : combien de l ?', '2,5')
  fireEvent.click(screen.getByRole('button', { name: 'Créer' }))
  await vi.waitFor(() => expect(sentTo('/inventory/items')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/inventory/items')[0][1]?.body))).toMatchObject({ code: 'HUI', unit: 'l', purchase_unit: 'Bidon', purchase_factor: '2.5', alert_threshold: null })
})

test('une entrée se saisit au sac, et une vente ne se corrige pas à la main', async () => {
  pointOfSale('/mouvements-stock?nouveau=1&article=s1', ['stock_movement.view', 'stock_movement.create'], {
    'GET /api/v1/inventory/items?archived=1 @e1': [200, { currency: 'USD', value: '9.00', items: [rice] }],
    'GET /api/v1/inventory/warehouses?archived=1 @e1': [200, stores],
    'GET /api/v1/inventory/movements?item=s1&warehouse=&kind=&page=1 @e1': [200, { count: 1, next: null, results: [sold] }],
    'POST /api/v1/inventory/movements @e1': [201, []],
  })
  fireEvent.change(await screen.findByLabelText('Quantité (Sac)'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Prix par Sac (USD)'), { target: { value: '37,50' } })
  expect(screen.getByText(/Total : 75,00/)).toBeTruthy()
  expect(screen.getByText('Manquait : 0,25 kg')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Corriger/ })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer l’entrée' }))
  await vi.waitFor(() => expect(sentTo('/inventory/movements')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/inventory/movements')[0][1]?.body))).toMatchObject({
    kind: 'entree', warehouse_id: 'w1', target_id: null, lines: [{ item_id: 's1', quantity: '2', packaged: true, unit_price: '37.50' }],
  })
})

const milk = { ...rice, id: 's9', code: 'LAIT', name: 'Lait', unit: 'l', purchase_unit: '', purchase_factor: null, low: false, tracks_expiry: true, expiry_alert_days: null, next_expiry: '2026-12-20', expiry_state: 'perime' }
const oldMilk = { id: 'b1', item_id: 's9', item_name: 'Lait', unit: 'l', warehouse_id: 'w2', warehouse_name: 'Cuisine', lot: 'A12', expires_on: '2026-12-20', quantity: '2.000000', value: '4.00', state: 'perime', version: 2 }
const dates = { currency: 'USD', today: '2026-12-23', rows: [oldMilk, { ...oldMilk, id: 'b2', lot: '', expires_on: '2027-12-20', state: 'bon' }, { ...oldMilk, id: null, lot: '', expires_on: null, quantity: '3.000000', state: 'sans_date', version: null }] }
const milkMoves = {
  'GET /api/v1/inventory/items?archived=1 @e1': [200, { currency: 'USD', value: '9.00', items: [milk] }],
  'GET /api/v1/inventory/warehouses?archived=1 @e1': [200, stores],
  'GET /api/v1/inventory/batches @e1': [200, dates],
} satisfies Record<string, [number, unknown]>

test('les péremptions mènent à la perte du lot périmé, et le stock ancien se date', async () => {
  pointOfSale('/peremptions', ['stock_item.view', 'stock_movement.create'], {
    ...milkMoves,
    'POST /api/v1/inventory/batches @e1': [201, dates],
    'GET /api/v1/inventory/movements?item=s9&warehouse=w2&kind=&page=1 @e1': [200, { count: 0, next: null, results: [] }],
    'POST /api/v1/inventory/movements @e1': [201, []],
  })
  expect(await screen.findByRole('region', { name: 'Périmé, à retirer' })).toBeTruthy()
  expect(screen.queryByRole('region', { name: 'Encore bon' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Donner une date à Lait' }))
  fireEvent.change(screen.getByLabelText('Date de péremption'), { target: { value: '2027-01-15' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await vi.waitFor(() => expect(sentTo('/inventory/batches').at(-1)?.[1]?.body).toBeTruthy())
  expect(JSON.parse(String(sentTo('/inventory/batches').find(([, o]) => o?.body)![1]?.body))).toEqual({ item_id: 's9', warehouse_id: 'w2', quantity: '3', expires_on: '2027-01-15', lot: '' })
  fireEvent.click(screen.getByRole('link', { name: 'Retirer Lait en perte' }))
  fireEvent.change(await screen.findByLabelText('Motif'), { target: { value: 'Périmé' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer la perte' }))
  await vi.waitFor(() => expect(sentTo('/inventory/movements').some(([, o]) => o?.body)).toBe(true))
  expect(JSON.parse(String(sentTo('/inventory/movements').find(([, o]) => o?.body)![1]?.body))).toMatchObject({ kind: 'perte', warehouse_id: 'w2', lines: [{ item_id: 's9', quantity: '2', batch_id: 'b1' }] })
})

test('une date proche se confirme avant d\'entrer en stock', async () => {
  const replies = pointOfSale('/mouvements-stock?nouveau=1&article=s9', ['stock_item.view', 'stock_movement.create'], {
    ...milkMoves,
    'GET /api/v1/inventory/movements?item=s9&warehouse=&kind=&page=1 @e1': [200, { count: 0, next: null, results: [] }],
    'POST /api/v1/inventory/movements @e1': [409, { code: 'PEREMPTION_PROCHE', message: 'Périme bientôt : Lait.' }],
  })
  const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
  await screen.findByLabelText('Date de péremption')
  fill('Quantité (l)', '4')
  fill('Prix par l (USD)', '1')
  fill('Date de péremption', '2026-12-26')
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer l’entrée' }))
  const accept = await screen.findByRole('button', { name: 'Accepter cette date et enregistrer' })
  replies['POST /api/v1/inventory/movements @e1'] = [201, []]
  fireEvent.click(accept)
  const bodies = () => sentTo('/inventory/movements').filter(([, o]) => o?.body).map(([, o]) => JSON.parse(String(o?.body)))
  await vi.waitFor(() => expect(bodies()).toHaveLength(2))
  expect(bodies()[0].confirm_expiry).toBeUndefined()
  expect(bodies()[1]).toMatchObject({ confirm_expiry: true, operation_id: bodies()[0].operation_id, lines: [{ expires_on: '2026-12-26', lot: '' }] })
})

test('une recette s\'écrit en grammes, et un coût incomplet ne donne pas de marge', async () => {
  const stock = [{ id: 's1', code: 'RIZ', name: 'Riz', unit: 'kg', units: ['kg', 'g'], average_cost: '2.000000', active: true }]
  const chicken = { id: 'i1', name: 'Poulet', category_name: 'Plats', version: 4, lines: [], price_ht: '10.78', cost: null, complete: true, margin: null, ratio: null }
  const soup = { ...chicken, id: 'i2', name: 'Soupe', lines: [{ stock_item_id: 's1', quantity: '100.000000', unit: 'g' }], cost: '0.20', complete: false }
  const book = { active: true, currency: 'USD', stock_items: stock, items: [chicken, soup], options: [] }
  pointOfSale('/recettes', ['recipe.view', 'recipe.edit'], {
    'GET /api/v1/pos/recipes @e1': [200, book],
    'PUT /api/v1/pos/menu-items/i1/recipe @e1': [200, book],
  })
  expect(await screen.findByText('Coût incomplet')).toBeTruthy()
  expect(screen.getByText('100 g Riz')).toBeTruthy()
  expect(screen.queryByText(/marge .* sur/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Recette : Poulet' }))
  fireEvent.change(screen.getByLabelText('Ajouter un ingrédient'), { target: { value: 's1' } })
  fireEvent.change(screen.getByLabelText('Quantité'), { target: { value: '150' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  const put = () => vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url).endsWith('/recipe') && init?.method === 'PUT')
  await vi.waitFor(() => expect(put()).toHaveLength(1))
  expect(JSON.parse(String(put()[0][1]?.body))).toEqual({ version: 4, lines: [{ stock_item_id: 's1', quantity: '150', unit: 'g' }] })
})

const sheetLine = {
  item_id: 's1', code: 'PRI', name: 'Primus', family: 'Boissons', unit: 'piece', purchase_unit: 'Casier', purchase_factor: '12.000000',
  counted: null, note: '', counted_by: null, expected: null, gap: null, value: null,
}
const countSheet = {
  id: 'n1', number: 3, status: 'ouvert', warehouse_id: 'w1', warehouse_name: 'Réserve', opened_at: '2026-12-23T12:00:00Z', opened_by: 'Joël Mutombo', submitted_at: null, submitted_by: null,
  closed_at: null, closed_by: null, reason: '', version: 1, currency: 'USD', waiting: 2, lines: [sheetLine, { ...sheetLine, item_id: 's2', code: 'RIZ', name: 'Riz', unit: 'kg', purchase_unit: '', purchase_factor: null, counted: '4.000000' }],
}

test('on compte au casier et à la pièce, sans voir ce qui est attendu', async () => {
  pointOfSale('/inventaires/n1', ['stock_item.view', 'stock_movement.create'], {
    'GET /api/v1/inventory/counts/n1 @e1': [200, countSheet],
    'GET /api/v1/inventory/items @e1': [200, { currency: 'USD', value: '0.00', items: [] }],
    'PUT /api/v1/inventory/counts/n1/lines @e1': [200, countSheet],
    'POST /api/v1/inventory/counts/n1/submit @e1': [200, countSheet],
  })
  const beer = within(await screen.findByRole('form', { name: 'Primus' }))
  expect(screen.queryByText('Attendu')).toBeNull()
  expect(screen.getByText('2 sorties de vente attendent la fin de l’inventaire.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Annuler l’inventaire' })).toBeNull()
  fireEvent.change(beer.getByLabelText('Casier'), { target: { value: '2' } })
  fireEvent.change(beer.getByLabelText('Quantité (pièce(s))'), { target: { value: '5' } })
  expect(beer.getByText('Enregistrer 29 pièce(s)')).toBeTruthy()
  fireEvent.click(beer.getByRole('button', { name: 'Enregistrer Primus' }))
  const puts = () => vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url).endsWith('/lines') && init?.method === 'PUT')
  await vi.waitFor(() => expect(puts()).toHaveLength(1))
  expect(JSON.parse(String(puts()[0][1]?.body))).toEqual({ lines: [{ item_id: 's1', counted: '29.000000', note: '' }] })
  expect(screen.getByText(/1 article n’est pas compté/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Terminer le comptage' }))
  await vi.waitFor(() => expect(sentTo('/submit')).toHaveLength(1))
})

test('un responsable voit les écarts et leur valeur avant de valider', async () => {
  const lines = [
    { ...sheetLine, counted: '20.000000', expected: '24.000000', gap: '-4.000000', value: '-4.20', note: 'Casse' },
    { ...countSheet.lines[1], expected: '4.000000', gap: '0.000000', value: '0.00' },
  ]
  pointOfSale('/inventaires/n1', ['stock_item.view', 'stock_count.validate'], {
    'GET /api/v1/inventory/counts/n1 @e1': [200, { ...countSheet, status: 'a_valider', version: 2, lines }],
    'POST /api/v1/inventory/counts/n1/validate @e1': [200, countSheet],
  })
  expect((await screen.findByText(/1 écart/)).textContent).toMatch(/4,20 USD en moins, 0,00 USD en plus/)
  expect(screen.queryByText('Riz')).toBeNull()
  fireEvent.click(screen.getByLabelText('Montrer aussi les articles sans écart'))
  expect(screen.getByText('Riz')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Valider les écarts' }))
  await vi.waitFor(() => expect(sentTo('/validate')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/validate')[0][1]?.body))).toEqual({ version: 2 })
})

const noValue = { opening_value: '0.00', entries_value: '0.00', consumption_value: '0.00', losses_value: '0.00', gaps_value: '0.00', transfers_value: '0.00', closing_value: '0.00', rotation: null }
const stockItem = {
  ...noValue, item_id: 's1', code: 'RIZ', name: 'Riz', family: 'Épicerie', unit: 'kg', opening: '10.000000', entries: '0.000000', consumption: '-6.000000', losses: '-1.000000', gaps: '0.000000', transfers: '0.000000',
  closing: '3.000000', opening_value: '20.00', consumption_value: '-12.00', losses_value: '-2.00', closing_value: '6.00', average_cost: '2.000000', rotation: '0.9', coverage: 5, idle: false, missing: '0.000000',
}
const stockReport = {
  establishment: 'Hôtel', currency: 'USD', start: '2026-12-01', end: '2026-12-10', warehouse: '', days: 10, warehouses: [{ id: 'w1', name: 'Cuisine' }],
  totals: { ...stockItem, closing_value: '11.00', other_value: '0.00', without_cost: 1 }, families: [{ ...stockItem, name: '', other_value: '0.00', without_cost: 0 }],
  items: [stockItem, { ...stockItem, ...noValue, item_id: 's2', name: 'Sel', consumption: '0.000000', closing: '5.000000', closing_value: '5.00', coverage: null, idle: true, missing: '2.000000' }],
  losses: [{ id: 'm1', day: '2026-12-04', name: 'Riz', unit: 'kg', warehouse: 'Réserve', quantity: '-1.000000', value: '-2.00', reason: 'Sac percé', by: 'Joël Mutombo' }], gaps: [],
}

test('le rapport de stock montre la consommation, les pertes et ce qui dort', async () => {
  pointOfSale('/rapports-de-stock', ['stock_report.view'], {
    'GET /api/v1/inventory/reports @e1': [200, stockReport],
    'GET /api/v1/inventory/reports?warehouse=w1 @e1': [200, { ...stockReport, warehouse: 'Cuisine', items: [] }],
  })
  const used = within(await screen.findByRole('region', { name: 'Consommation et rotation' }))
  expect(used.getAllByRole('row')[1].textContent).toBe('Riz6 kg12,00 USD0,95 jours')
  expect(within(screen.getByRole('region', { name: 'En stock, sans consommation' })).getByText('Sel')).toBeTruthy()
  expect(within(screen.getByRole('region', { name: 'Pertes' })).getByText('Réserve · Sac percé')).toBeTruthy()
  expect(within(screen.getByRole('region', { name: 'Vendu sans stock' })).getByText('2 kg')).toBeTruthy()
  expect(screen.getByText(/1 article en stock n’a pas de coût connu/)).toBeTruthy()
  expect(screen.getByLabelText<HTMLInputElement>('Du').value).toBe('2026-12-01')
  fireEvent.change(screen.getByLabelText('Dépôt'), { target: { value: 'w1' } })
  expect(await screen.findByText('Aucun stock ni mouvement sur cette période.')).toBeTruthy()
})

const seller = {
  id: 'f1', code: 'F0001', name: 'Bralima', category: 'Boissons', phone: '+243812345678', email: '', status: 'actif', open_here: true, tax_identifiers: [], category_id: null, payment_term_id: null,
  currency: '', language: 'fr', lead_time_days: null, delivery_days: [], minimum_order: null, notes: '', block_reason: '', block_invoices: false, merged_into_id: null, merged_into_name: '',
  contacts: [{ name: 'Awa', role: '', phone: '+243812345678', email: '', is_primary: false }], addresses: [], documents: [], establishments: ['Hôtel'], version: 1,
}
const buyingSetup = { today: '2026-12-23', currency: 'USD', currencies: ['CDF', 'USD'], categories: [], terms: [] }

test('un fournisseur proche est signalé avant d’en créer un second', async () => {
  const replies = pointOfSale('/fournisseurs', ['supplier.view', 'supplier.create'], {
    'GET /api/v1/purchasing/suppliers?q=&page=1 @e1': [200, { count: 1, next: null, previous: null, results: [seller] }],
    'GET /api/v1/purchasing/setup @e1': [200, buyingSetup],
    'GET /api/v1/purchasing/suppliers/f1 @e1': [200, seller],
    'POST /api/v1/purchasing/suppliers @e1': [409, { code: 'DOUBLON_PROBABLE', message: 'x', candidates: [{ id: 'f1', number: 'F0001', name: 'Bralima', reasons: ['nom'] }] }],
  })
  expect(await screen.findByText('Boissons · +243812345678')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Nouveau fournisseur' }))
  fireEvent.change(screen.getByLabelText('Raison sociale'), { target: { value: 'Bralima SARL' } })
  fireEvent.click(screen.getByRole('button', { name: 'Créer' }))
  expect((await screen.findByRole('alert')).textContent).toMatch(/Bralima \(F0001\) · nom proche/)
  replies['POST /api/v1/purchasing/suppliers @e1'] = [201, seller]
  fireEvent.click(screen.getByRole('button', { name: 'Créer quand même' }))
  expect(await screen.findByRole('heading', { name: 'Bralima' })).toBeTruthy()
  const sent = vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url).endsWith('/suppliers') && init?.method === 'POST')
  expect(JSON.parse(String(sent[1][1]?.body))).toMatchObject({ name: 'Bralima SARL', force: true })
})

test('qui propose un compte bancaire ne peut pas le valider', async () => {
  const account = { id: 'b1', hint: '6789', status: 'en_attente', proposed_by: 'Ada', created_at: '2026-12-20T10:00:00Z', decided_by: '', decided_at: null, mine: true }
  pointOfSale('/fournisseurs/f1', ['supplier.view', 'supplier.view_bank', 'supplier.edit_bank', 'supplier.approve_bank'], {
    'GET /api/v1/purchasing/suppliers/f1 @e1': [200, seller],
    'GET /api/v1/purchasing/setup @e1': [200, buyingSetup],
    'GET /api/v1/purchasing/suppliers/f1/bank-accounts @e1': [200, [account]],
    'POST /api/v1/purchasing/bank-accounts/b1/reveal @e1': [200, { holder: 'Bralima', bank: 'Banque X', account: '0001236789', swift: '' }],
  })
  expect(await screen.findByText('Compte finissant par 6789')).toBeTruthy()
  expect(screen.getByText(/appelez le fournisseur/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Valider' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Retirer ma proposition' })).toBeTruthy()
  expect(screen.queryByText(/0001236789/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Voir le compte finissant par 6789' }))
  expect(await screen.findByText('Bralima · Banque X · 0001236789')).toBeTruthy()
})

test('le prix convenu se compare à l’unité de stock', async () => {
  const price = { id: 'p1', price: '40.000000', currency: 'USD', from_quantity: '0.000000', starts_on: '2026-12-01', ends_on: null, everywhere: true, unit_price: '2.000000', state: 'en_cours' }
  const line = {
    id: 'l1', supplier_id: 'f1', supplier_name: 'Marsavco', supplier_status: 'actif', stock_item_id: 's1', item_code: 'HUILE', item_name: 'Huile', item_archived: false, unit: 'l', reference: 'H20',
    purchase_unit: 'Carton', factor: '20.000000', minimum: null, multiple: null, lead_time_days: null, is_weighed: false, is_cold: false, is_preferred: true, status: 'actif', version: 1, prices: [price], current: price,
  }
  pointOfSale('/prix-fournisseurs', ['supplier.view', 'supplier_price.view', 'supplier_price.edit'], {
    'GET /api/v1/purchasing/supplier-items @e1': [200, [line]],
    'GET /api/v1/purchasing/setup @e1': [200, buyingSetup],
    'POST /api/v1/purchasing/supplier-items/l1/prices @e1': [201, line],
  })
  expect(await screen.findByText('40,00 USD / Carton')).toBeTruthy()
  expect(screen.getByText(/soit 2,00 USD \/ l/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Prix de Huile (Marsavco)' }))
  expect(screen.getByText('Tous les établissements')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Prix / Carton'), { target: { value: '38,5' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter le prix' }))
  await vi.waitFor(() => expect(sentTo('/prices')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/prices')[0][1]?.body))).toEqual({ price: '38.5', currency: 'USD', from_quantity: '0', starts_on: '2026-12-23', ends_on: null, everywhere: false })
})

const request = {
  id: 'd1', kind: 'purchase_order', label: 'approvals.kinds.purchase_order', route: '', object_id: 'o1', object_version: 2, reference: 'BC-7', title: 'Bralima', amount: '1200.0000', currency: 'USD',
  establishment_name: 'Hôtel', requested_by_name: 'Awa T', created_at: '2026-12-22T10:00:00Z', closed_at: null, status: 'en_attente', late: true, can_decide: true, behalf_name: 'Léa D',
  steps: [{ position: 1, role_name: 'Contrôle', asked_at: '2026-12-22T10:00:00Z', late: true }, { position: 2, role_name: 'Direction', asked_at: null, late: false }], decisions: [],
}

test('un refus demande un motif, une délégation se voit avant de répondre', async () => {
  pointOfSale('/a-approuver', [], {
    'GET /api/v1/approvals?view=todo': [200, [request]],
    'GET /api/v1/approval-delegations': [200, { today: '2026-12-23', candidates: [], delegations: [] }],
    'POST /api/v1/approvals/d1/decide': [200, request],
  })
  expect(await screen.findByText('Commande BC-7')).toBeTruthy()
  expect(screen.getByText('version 2')).toBeTruthy()
  expect(screen.getByText('En retard')).toBeTruthy()
  expect(screen.getByText('Vous répondrez avec le pouvoir délégué par Léa D.')).toBeTruthy()
  expect(screen.getByText(/Étape 2, Direction/).textContent).toMatch(/après l’étape précédente/)
  fireEvent.click(screen.getByRole('button', { name: 'Refuser : Commande BC-7' }))
  expect(screen.getByLabelText<HTMLInputElement>('Motif').required).toBe(true)
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'Trop cher' } })
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer le refus' }))
  await vi.waitFor(() => expect(sentTo('/decide')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/decide')[0][1]?.body))).toEqual({ outcome: 'refuse', comment: 'Trop cher' })
})

test('un circuit se règle par tranches et signale un plafond trop bas', async () => {
  const circuit = (id: string | null, name: string) => ({ establishment_id: id, establishment_name: name, currency: 'USD', editable: true, version: 0, tiers: [] })
  const kind = {
    kind: 'purchase_order', label: 'approvals.kinds.purchase_order', circuits: [circuit(null, ''), circuit('e1', 'Hôtel')],
    roles: [{ id: 'r1', name: 'Direction', limit: '500.0000' }, { id: 'r2', name: 'Groupe', limit: null }],
  }
  pointOfSale('/circuits-approbation', [], {
    'GET /api/v1/approval-policies': [200, [kind]],
    'PUT /api/v1/approval-policies/purchase_order': [200, [kind]],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Régler le circuit : Toute l’organisation' }))
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter une tranche' }))
  const first = within(screen.getByRole('group', { name: 'Tranche 1' }))
  fireEvent.change(first.getByLabelText('Jusqu’à (USD, compris)'), { target: { value: '1 000,5' } })
  fireEvent.change(first.getByLabelText('Étape 1'), { target: { value: 'r1' } })
  expect(first.getByText(/Le plafond du rôle « Direction »/)).toBeTruthy()
  fireEvent.change(first.getByLabelText('Jusqu’à (USD, compris)'), { target: { value: '500' } })
  expect(first.queryByText(/Le plafond du rôle/)).toBeNull()
  const last = within(screen.getByRole('group', { name: 'Au-delà' }))
  fireEvent.change(last.getByLabelText('Étape 1'), { target: { value: 'r1' } })
  fireEvent.click(last.getByRole('button', { name: 'Ajouter une étape' }))
  fireEvent.change(last.getByLabelText('Étape 2'), { target: { value: 'r2' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer le circuit' }))
  const sent = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'PUT')
  await vi.waitFor(() => expect(sent()).toHaveLength(1))
  expect(JSON.parse(String(sent()[0][1]?.body))).toEqual({
    establishment_id: null, version: 0, tiers: [{ up_to: '500', steps: ['r1'] }, { up_to: null, steps: ['r1', 'r2'] }],
  })
})

const orderVersion = {
  number: 1, status: 'brouillon', warehouse_id: 'w1', warehouse_name: 'Réserve', payment_term_id: null, payment_term_name: '', expected_on: null, note: '',
  total_ht: '20.00', total_tax: '0.00', total: '20.00', base_total: null, base_currency: '', exchange_rate: null, submitted_at: null, approved_at: null, fees: [], sendings: [],
  lines: [{
    line_key: 'k1', stock_item_id: 's1', department_id: null, label: 'Riz', reference: '', quantity: '2.000000', unit: 'Sac', factor: '25.000000', stock_unit: 'kg', unit_price: '10.000000', agreed_price: '9.000000',
    discount_percent: '0.00', tax_id: null, tax_name: '', tax_rate: '0.0000', expected_on: null, total_ht: '20.00', total_tax: '0.00', stock: '7.000000', incoming: '100.000000', increase: '12.0', last_supplier: 'Marsavco', received: '0.000000',
  }],
}
const purchase = {
  id: 'o1', number: '', direct: false, cash: null, status: 'brouillon', supplier_id: 'f1', supplier_name: 'Bralima', currency: 'USD', buyer: 'Awa T', contact_name: '', contact_email: 'awa@bralima.test', contact_phone: '', internal_note: '',
  promised_on: null, first_promised_on: null, supplier_reference: '', closing_reason: '', version: 3, priced: true, notice_due: false, chasable: false, requests: [], versions: [orderVersion],
  can_answer: false, alerts: [{ code: 'prix_convenu', line_key: 'k1', label: 'Riz', value: '9', currency: '', count: 0 }], changes: [], answers: [], received: 'aucune', receipts: [], invoiced: 'aucune', invoices: [],
}
const orderScreen = {
  'GET /api/v1/purchasing/setup @e1': [200, buyingSetup],
  'GET /api/v1/purchasing/orders/setup @e1': [200, { taxes: [], departments: [{ id: 'd1', name: 'Cuisine', status: 'actif', version: 1 }], warehouses: [{ id: 'w1', name: 'Réserve', is_default: true }], direct_limit: 100, main_currency: 'USD', temperature: false, cash_register: 'Caisse A', cash_currencies: ['USD'] }],
  'GET /api/v1/inventory/items @e1': [200, { currency: 'USD', items: [], warehouses: [] }],
  'GET /api/v1/purchasing/supplier-items?supplier=f1 @e1': [200, []],
} satisfies Record<string, Reply>

test('une commande s’enregistre puis se soumet, et un refus garde la saisie', async () => {
  const replies = pointOfSale('/commandes-achat/o1', ['purchase_order.view', 'purchase_order.create', 'purchase_order.edit'], {
    ...orderScreen,
    'GET /api/v1/purchasing/orders/o1 @e1': [200, purchase],
    'PATCH /api/v1/purchasing/orders/o1 @e1': [200, { ...purchase, version: 4 }],
    'POST /api/v1/purchasing/orders/o1/submit @e1': [409, { code: 'COMMANDE_INCOMPLETE', message: 'Commande incomplète : indiquez le service.' }],
  })
  expect(await screen.findByText('Riz : plus cher que le prix convenu (9,00 USD).')).toBeTruthy()
  expect(await screen.findByText('en stock : 7 kg, déjà commandé : 100 kg')).toBeTruthy()
  // Aucune taxe réglée : l'écran n'en propose pas.
  expect(screen.queryByLabelText('Taxe')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter une ligne libre' }))
  fireEvent.change(screen.getByLabelText('Libellé'), { target: { value: 'Affûtage' } })
  fireEvent.change(screen.getAllByLabelText('Prix unitaire hors taxe (USD)')[1], { target: { value: '12,5' } })
  replies['GET /api/v1/purchasing/orders/o1 @e1'] = [200, { ...purchase, version: 4 }]
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer et soumettre' }))
  expect(await screen.findByText('Commande incomplète : indiquez le service.')).toBeTruthy()
  const saved = JSON.parse(String(vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'PATCH')![1]?.body))
  expect(saved).toMatchObject({ version: 3, lines: [{ line_key: 'k1', quantity: '2', unit_price: '10' }, { line_key: null, label: 'Affûtage', unit_price: '12.5', department_id: null }] })
  expect(JSON.parse(String(sentTo('/submit')[0][1]?.body))).toEqual({ version: 4 })
})

test('une nouvelle version montre ce qui change et laisse l’ancienne valable', async () => {
  const valid = { ...orderVersion, status: 'en_vigueur', lines: [{ ...orderVersion.lines[0], stock: null, incoming: null, increase: null }] }
  pointOfSale('/commandes-achat/o1', ['purchase_order.view', 'purchase_order.approve', 'purchase_order.send'], {
    ...orderScreen,
    'GET /api/v1/purchasing/orders/o1 @e1': [200, {
      ...purchase, number: 'BC-1', status: 'envoyee', can_answer: true, alerts: [], versions: [{ ...orderVersion, number: 2, status: 'en_approbation' }, valid],
      changes: [{ kind: 'modifiee', label: 'Riz', quantity_before: '2.000000', quantity_after: '5.000000', price_before: '10.000000', price_after: '10.000000', details: ['taxe'] }, { kind: 'modifiee', label: 'Sel', quantity_before: null, quantity_after: null, price_before: null, price_after: null, details: ['remise', 'date'] }],
      answers: [{ version: 2, position: 1, role: 'Direction', outcome: 'en_attente', person: '', comment: '', decided_at: null }],
    }],
    'POST /api/v1/purchasing/orders/o1/send @e1': [200, purchase],
  })
  expect(await screen.findByText('Riz : 2 × 10,00 USD devient 5 × 10,00 USD (change aussi : taxe)')).toBeTruthy()
  expect(screen.getByText('Sel, ce qui change : remise, date')).toBeTruthy()
  expect(screen.getByText(/La version 2 attend un accord/)).toBeTruthy()
  expect(screen.getByText(/\+12 % depuis le dernier achat \(Marsavco\)/)).toBeTruthy()
  expect(screen.getByRole('link', { name: 'Répondre à la demande' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Enregistrer' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer au fournisseur' }))
  fireEvent.change(screen.getByLabelText('Moyen'), { target: { value: 'telephone' } })
  fireEvent.click(screen.getAllByRole('button', { name: 'Envoyer au fournisseur' })[1])
  await vi.waitFor(() => expect(sentTo('/send')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/send')[0][1]?.body))).toEqual({ version: 3, channel: 'telephone', sent_on: null })
})

const receiptLine = {
  line_key: 'k1', stock_item_id: 's1', label: 'Riz', unit: 'Sac', factor: '25.000000', by_stock_unit: false, stock_unit: 'kg', warehouse_id: 'w1', warehouse_name: 'Réserve', delivered: null,
  refused: '0.000000', accepted: '0.000000', refusal_reason: '', lot: '', expires_on: null, temperature: null, net_price: null, fees: null, unit_cost: null, value: null,
}
const awaitedCredit = { invoice_id: 'fa1', invoice_number: 'F-1', supplier_id: 'f1', supplier: 'Bralima', kind: 'retour', return_id: 'rt1', return_number: 'RF-1', since: '2026-12-20', days: 3, amount: '80.00', received: '0.00', left: '80.00', currency: 'USD' }
const receipt = {
  id: 'rc1', number: '', status: 'en_controle', order_id: 'o1', order_number: 'BC-1', direct: false, supplier_name: 'Bralima', received_on: '2026-12-20', delivery_note: '', excess_asked: false, refused: false,
  value: null, base_currency: '', supplier_blocked: false, photo_type: '', excess_reason: '', by_buyer: true, validated_by: '', validated_at: null, reversed_by: '', reversed_at: null, reversal_reason: '', version: 1, blind: false, returns: [], returnable: false,
  lines: [receiptLine], same_note: [], warehouses: [{ id: 'w1', name: 'Réserve', is_default: true }],
  order_lines: [{ line_key: 'k1', label: 'Riz', unit: 'Sac', factor: '25.000000', stock_unit: 'kg', ordered: '4.000000', remaining: '2.000000', is_weighed: false, needs_temperature: false, tracks_expiry: false, warehouse_id: 'w1' }],
}
const bodiesOf = (method: string, end: string) => vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url).endsWith(end) && init?.method === method).map(([, init]) => JSON.parse(String(init?.body)))

test('le suivi montre les retards, et une relance part de la commande', async () => {
  const late = { id: 'o1', number: 'BC-1', supplier: 'Bralima', due: '2026-12-20', days: 3, received: 'partielle', sending: 'envoye', reminded_at: null }
  pointOfSale('/suivi-achats', ['purchase_order.view', 'purchase_order.send'], {
    ...orderScreen,
    'GET /api/v1/purchasing/board @e1': [200, {
      day: '2026-12-23', to_order: 2, to_order_urgent: 1, today: [], late: [late], to_send: [{ ...late, id: 'o2', number: 'BC-2', days: 0, received: 'aucune', sending: 'echec' }], undated: [], invoices: [{ id: 'fa1', number: 'F-1', supplier: 'Bralima', days: 3, amount: '100.00', currency: 'USD', asked: true }], credits: [awaitedCredit],
      to_approve: [{ id: 'o3', number: 'BC-3', title: 'Marsavco', role: 'Direction', asked_at: '2026-12-21T09:00:00Z', late: true }],
    }],
    'GET /api/v1/purchasing/orders/o1 @e1': [200, { ...purchase, number: 'BC-1', status: 'envoyee', chasable: true, alerts: [], versions: [{ ...orderVersion, status: 'en_vigueur' }] }],
    'POST /api/v1/purchasing/orders/o1/chase @e1': [200, purchase],
  })
  expect(await screen.findByText('3 jours de retard')).toBeTruthy()
  expect(screen.getByText('Retour RF-1 · facture F-1 · 80,00 USD')).toBeTruthy()
  expect(screen.getByText('Aucune livraison attendue aujourd’hui.')).toBeTruthy()
  expect(screen.getByText('Échec')).toBeTruthy()
  expect(screen.getByText('2 lignes validées attendent une commande · 1 urgente')).toBeTruthy()
  expect(screen.getByText('Réponse en retard')).toBeTruthy()
  expect(screen.getByText(/datée d’il y a 3 jours · 100,00 USD à éclaircir/)).toBeTruthy()
  fireEvent.click(screen.getByRole('link', { name: 'BC-1' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Relancer le fournisseur' }))
  expect((screen.getByLabelText('E-mail') as HTMLInputElement).value).toBe('awa@bralima.test')
  fireEvent.click(screen.getAllByRole('button', { name: 'Relancer le fournisseur' })[1])
  await vi.waitFor(() => expect(sentTo('/chase')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/chase')[0][1]?.body))).toEqual({ version: 3, channel: 'email', email: 'awa@bralima.test', message: '' })
})

const requestLine = {
  id: 'l1', stock_item_id: 'i1', label: 'Riz', quantity: '30.000000', approved_quantity: null, unit: '', factor: '1.000000', stock_unit: 'kg', estimated_price: null,
  ordered: '0.000000', received: '0.000000', dropped: '0.000000', orders: [], stock: '2.000000', threshold: '5.000000', incoming: '25.000000', short_notice: true,
}
const purchaseRequest = {
  id: 'r1', number: 'DA-1', status: 'soumise', department_id: 'd1', department: 'Cuisine', warehouse_id: 'w1', warehouse: 'Réserve', needed_on: '2099-01-10', urgent: false, urgency_reason: '', note: '',
  currency: 'USD', requested_by: 'Awa', decided_by: '', submitted_at: '2026-12-23T09:00:00Z', decided_at: null, reason: '', version: 4, priced: false, estimate: null, mine: false, can_answer: true, cancellable: true, files: [], lines: [requestLine],
}

test('un service demande un article sous le seuil et envoie sa demande', async () => {
  pointOfSale('/demandes-achat/nouvelle', ['purchase_request.view', 'purchase_request.create'], {
    'GET /api/v1/purchasing/requests/setup @e1': [200, {
      departments: [{ id: 'd1', name: 'Cuisine', warehouse_id: 'w2', status: 'actif', version: 1 }], currency: 'USD', priced: false,
      warehouses: [{ id: 'w1', name: 'Réserve', is_default: true }, { id: 'w2', name: 'Chambre froide', is_default: false }],
      items: [{ id: 'i1', code: 'RIZ', name: 'Riz', unit: 'kg', purchase_unit: 'Sac', purchase_factor: '25.000000', alert_threshold: '5.000000', total: '2.000000', low: true, incoming: '25.000000', lead_time_days: null, stock: { w2: '2.000000' } }],
    }],
    'POST /api/v1/purchasing/requests @e1': [201, { ...purchaseRequest, status: 'brouillon', version: 1 }],
    'POST /api/v1/purchasing/requests/r1/submit @e1': [200, purchaseRequest],
    'GET /api/v1/purchasing/requests/r1 @e1': [200, { ...purchaseRequest, mine: true, can_answer: false }],
  })
  fireEvent.change(await screen.findByLabelText('Service'), { target: { value: 'd1' } })
  expect((screen.getByLabelText('Dépôt de destination') as HTMLSelectElement).value).toBe('w2')
  fireEvent.change(screen.getByLabelText('Date de besoin'), { target: { value: '2099-01-10' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter l’article sous le seuil' }))
  expect(screen.getByText('en stock : 2 kg · seuil : 5 kg · déjà commandé : 25 kg')).toBeTruthy()
  expect(screen.queryByLabelText(/Prix estimé/)).toBeNull()
  fireEvent.change(screen.getByLabelText('Quantité (Sac)'), { target: { value: '2' } })
  expect(screen.getByText('Soit 50 kg')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la demande' }))
  expect(await screen.findByText('À valider')).toBeTruthy()
  expect(bodiesOf('POST', '/purchasing/requests')[0]).toEqual({
    department_id: 'd1', warehouse_id: 'w2', needed_on: '2099-01-10', urgent: false, urgency_reason: '', note: '', lines: [{ stock_item_id: 'i1', by_purchase_unit: true, quantity: '2' }],
  })
  expect(bodiesOf('POST', '/requests/r1/submit')).toEqual([{ version: 1 }])
})

test('le responsable réduit une quantité avant de valider', async () => {
  pointOfSale('/demandes-achat/r1', ['purchase_request.view', 'purchase_request.approve'], {
    'GET /api/v1/purchasing/requests/r1 @e1': [200, purchaseRequest],
    'POST /api/v1/purchasing/requests/r1/approve @e1': [200, { ...purchaseRequest, status: 'validee', can_answer: false }],
  })
  fireEvent.change(await screen.findByLabelText('Quantité accordée : Riz'), { target: { value: '12,5' } })
  expect(screen.getByText(/plus proche que le délai/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Valider' }))
  await vi.waitFor(() => expect(bodiesOf('POST', '/approve')).toEqual([{ version: 4, lines: [{ id: 'l1', quantity: '12.5' }] }]))
})

test('les demandes validées deviennent des commandes après un aperçu', async () => {
  pointOfSale('/demandes-a-commander', ['purchase_order.view', 'purchase_order.create', 'supplier_price.view', 'supplier.view'], {
    ...orderScreen,
    'GET /api/v1/purchasing/requests/to-order @e1': [200, [{ line_id: 'l1', request_id: 'r1', number: 'DA-1', department: 'Cuisine', needed_on: '2099-01-10', urgent: true, label: 'Riz', stocked: true, left: '30.000000', unit: '', stock_unit: 'kg', sellers: [{ id: 's1', name: 'Bralima', is_preferred: true }] }]],
    'GET /api/v1/purchasing/suppliers?page_size=100&page=1 @e1': [200, { count: 0, next: null, results: [] }],
    'POST /api/v1/purchasing/requests/plan @e1': [200, [{ supplier: 'Bralima', warehouse: 'Réserve', lines: [{ label: 'Riz', unit: 'Sac', factor: '25.000000', stock_unit: 'kg', quantity: '2.000000', need: '30.000000', rounded: true, requests: ['DA-1'] }] }]],
    'POST /api/v1/purchasing/requests/convert @e1': [201, [{ id: 'o1', supplier: 'Bralima' }]],
    'GET /api/v1/purchasing/orders/o1 @e1': [200, { ...purchase, requests: [{ line_key: 'k1', request_id: 'r1', number: 'DA-1', department: 'Cuisine', needed_on: '2099-01-10', urgent: true }] }],
  })
  fireEvent.click(await screen.findByRole('checkbox', { name: /Riz/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Voir les commandes à préparer' }))
  expect(await screen.findByText('Arrondi au conditionnement : 50 kg pour 30 kg demandés.')).toBeTruthy()
  expect(bodiesOf('POST', '/requests/convert')).toHaveLength(0)
  fireEvent.click(screen.getByRole('button', { name: 'Créer la commande' }))
  expect(await screen.findByText('Demandes d’origine')).toBeTruthy()
  expect(bodiesOf('POST', '/requests/convert')).toEqual([{ lines: [{ line_id: 'l1', supplier_id: 's1', quantity: null }] }])
})

test('les rapports d’achat mènent à l’historique d’un article', async () => {
  const group = { id: null, name: 'Bralima', value: '102.00', share: '100.0' }
  const paid = { id: 'l1', receipt_id: 'rc1', day: '2026-12-01', number: 'BR-1', supplier_id: 'f1', supplier: 'Bralima', quantity: '25.000000', price: '4.000000', currency: 'USD', main_price: '4.000000' }
  const items = [{ id: 's1', name: 'Riz', unit: 'kg' }]
  pointOfSale('/rapports-achats', ['purchase_report.view', 'purchase_order.view'], {
    'GET /api/v1/purchasing/reports @e1': [200, {
      establishment: 'Hôtel A', currency: 'USD', start: '2026-12-01', end: '2026-12-23', day: '2026-12-23',
      purchases: { total: '102.00', suppliers: [group], families: [], departments: [], items: [] },
      open: [{ order_id: 'o1', number: 'BC-1', supplier: 'Bralima', due: null, label: 'Riz', unit: 'Sac', quantity: '3.000000', value: '15.00' }],
      gaps: [{ receipt_id: 'rc1', order_id: 'o1', day: '2026-12-02', number: 'BR-1', supplier: 'Bralima', label: 'Riz', kind: 'refuse', reason: 'casse', note: '', unit: 'Sac', quantity: '1.000000', value: '10.00' }],
      not_invoiced: [{ receipt_id: 'rc1', order_id: 'o1', day: '2026-12-02', number: 'BR-1', supplier: 'Bralima', label: 'Riz', unit: 'Sac', quantity: '2.000000', value: '80.00', checking: true }],
      variances: [{ invoice_id: 'fa1', day: '2026-12-03', number: 'F-1', supplier: 'Bralima', label: 'Riz', kind: 'prix', amount: '16.00', currency: 'USD', outcome: 'accepte', accepted_by: 'Marie T', reason: 'Marché' }],
      schedule: { rows: [{ invoice_id: 'fa1', number: 'F-1', supplier: 'Bralima', invoiced_on: '2026-12-03', due_on: '2026-12-20', days: 3, amount: '336.00', currency: 'USD' }], totals: [{ currency: 'USD', amount: '336.00', late: '336.00' }] },
      prices: [{ item_id: 's1', code: 'RIZ', name: 'Riz', unit: 'kg', from_price: '4.000000', to_price: '5.000000', lowest: '4.000000', highest: '5.000000', change: '25.0', purchases: 2 }],
      suppliers: [{ id: 'f1', name: 'Bralima', deliveries: 2, due: 2, on_time: 1, punctuality: '50.0', conformity: null, credits: 1, credit_days: 3 }], credits: [awaitedCredit],
      approvals: { asked: 1, approved: 0, refused: 1, returned: 0, pending: 0, delegated: 0, split: 0, average_hours: '2.5', rows: [{ order_id: 'o1', number: 'BC-1', title: 'Bralima', amount: '20.00', currency: 'USD', asked_by: 'Awa T', asked_at: '2026-12-02T09:00:00Z', closed_at: null, status: 'refusee', hours: '2.5', answered_by: ['Marie T'], delegated: false, comment: 'Trop cher', split: false }] },
    }],
    'GET /api/v1/purchasing/price-history?item=s1 @e1': [200, {
      currency: 'USD', items, prices: [paid, { ...paid, id: 'l2', day: '2026-12-05', supplier_id: 'f2', supplier: 'Marsavco', main_price: '5.000000', price: '10000.000000', currency: 'CDF' }],
      suppliers: [{ supplier_id: 'f1', supplier: 'Bralima', purchases: 1, last_day: '2026-12-01', last_price: '4.000000', average_price: '4.000000' }, { supplier_id: 'f2', supplier: 'Marsavco', purchases: 1, last_day: '2026-12-05', last_price: '5.000000', average_price: '5.000000' }],
    }],
  })
  expect(await screen.findByText('Achats reçus : 102,00 USD')).toBeTruthy()
  expect(screen.getByText('3 Sac')).toBeTruthy()
  expect(screen.getByText('cassé')).toBeTruthy()
  expect(screen.getByText('+25 %')).toBeTruthy()
  expect(screen.getByText('1 sur 2')).toBeTruthy()
  expect(screen.getByText(/1 refusée ou renvoyée/)).toBeTruthy()
  expect(screen.getByText(/facture en contrôle/)).toBeTruthy()
  expect(screen.getByText('Marie T · Marché')).toBeTruthy()
  expect(screen.getAllByText(/attendu depuis 3 jours/)).toHaveLength(2)
  expect(screen.getByText(/336,00 USD à payer, dont 336,00 USD en retard/)).toBeTruthy()
  fireEvent.click(screen.getByRole('link', { name: 'Riz' }))
  const chart = await screen.findByRole('img', { name: /Prix du 01\/12\/2026 au 05\/12\/2026/ })
  expect(chart.querySelectorAll('circle')).toHaveLength(2)
  fireEvent.keyDown(chart, { key: 'ArrowRight' })
  expect(screen.getByRole('status').textContent).toContain('5,00 USD')
  expect(screen.getByText(/10.000,00 CDF/)).toBeTruthy()
})

const billedLine = {
  id: 'il1', order_id: 'o1', order_number: 'BC-1', line_key: 'k1', fee_kind: '', label: 'Riz', unit: 'Sac', stock_unit: 'kg', quantity: '10.000000', unit_price: '42.000000', tax_id: null, tax_name: '', tax_rate: '0.000000',
  total_ht: '420.00', total_tax: '0.00', expected_quantity: '8.000000', expected_price: '40.000000', expected_tax_rate: '0.000000',
  gaps: [{ kind: 'quantite', net: '84.00', gross: '84.00', over: true, credit: false }, { kind: 'prix', net: '16.00', gross: '16.00', over: true, credit: false }],
}
const supplierBill = {
  id: 'fa1', supplier_id: 'f1', supplier_name: 'Bralima', supplier_number: 'F-1', status: 'en_ecart', invoiced_on: '2026-12-03', due_on: '2027-01-02', overdue: false, currency: 'USD', total: '420.00', disputed: '0.00', payable: '420.00',
  matched: true, asked: false, total_tax: '0.00', note: '', file_type: '', exchange_rate: null, base_currency: '', entered_by: 'Awa T', approved_by: '', approved_at: null, variance_by: '', variance_reason: '', rejected_by: '', rejection_reason: '',
  paid_on: null, payment_method: '', payment_reference: '', version: 2, can_accept: false, invoices_blocked: false, awaited: '0.00', credited: '0.00', refund: '0.00', expected_credits: [], credit_notes: [],
  written: { total_ht: '420.00', total_tax: '0.00', total: '420.00', difference: '0.00', tax_difference: '0.00', balanced: true }, lines: [billedLine],
}

test('une facture reprend ce qui est reçu, puis se rapproche', async () => {
  const receipt = (id: string, number: string, quantity: string) => ({ id, number, received_on: '2026-12-02', delivery_note: 'BL-7', order_id: 'o1', order_number: 'BC-1', lines: [{ line_key: 'k1', label: 'Riz', quantity }] })
  pointOfSale('/factures-fournisseurs/nouvelle', ['supplier_invoice.view', 'supplier_invoice.create'], {
    'GET /api/v1/purchasing/invoices/setup @e1': [200, { currencies: ['CDF', 'USD'], main_currency: 'USD', taxes: [] }],
    'GET /api/v1/purchasing/suppliers?page_size=100&page=1&q= @e1': [200, { count: 1, next: null, previous: null, results: [seller] }],
    'GET /api/v1/purchasing/invoices/billable?supplier=f1&currency=USD @e1': [200, {
      receipts: [receipt('rc1', 'BR-1', '5.000000'), receipt('rc2', 'BR-2', '3.000000')],
      orders: [{ id: 'o1', number: 'BC-1', lines: [{ line_key: 'k1', label: 'Riz', unit: 'Sac', stock_unit: 'kg', price: '40.000000', tax_id: null, ordered: '10.000000', left: '8.000000' }], fees: [{ kind: 'transport', left: '5.00', tax_id: null }] }],
    }],
    'POST /api/v1/purchasing/invoices @e1': [201, { ...supplierBill, version: 1 }],
    'POST /api/v1/purchasing/invoices/fa1/file @e1': [200, { ...supplierBill, version: 2 }],
    'POST /api/v1/purchasing/invoices/fa1/match @e1': [409, { code: 'TOTAL_DIFFERENT', message: 'Le total des lignes ne correspond pas.' }],
    'GET /api/v1/purchasing/invoices/fa1 @e1': [200, { ...supplierBill, status: 'saisie', matched: false }],
  })
  await screen.findByRole('option', { name: 'Bralima' })
  fireEvent.change(screen.getByLabelText('Fournisseur'), { target: { value: 'f1' } })
  // Deux livraisons d'un même article tiennent sur une ligne, avec les frais de la commande.
  fireEvent.click(await screen.findByRole('button', { name: 'Tout reprendre' }))
  expect((screen.getByLabelText('Quantité facturée (Sac)') as HTMLInputElement).value).toBe('8')
  expect((screen.getByLabelText('Montant hors taxe (USD)') as HTMLInputElement).value).toBe('5')
  expect(screen.getByText('Toutes les livraisons sont reprises.')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Prix unitaire facturé, hors taxe (USD)'), { target: { value: '42,5' } })
  fireEvent.change(screen.getByLabelText('Numéro écrit par le fournisseur'), { target: { value: 'F-1' } })
  fireEvent.change(screen.getByLabelText('Date de la facture'), { target: { value: '2026-12-03' } })
  fireEvent.change(screen.getByLabelText('Total taxes comprises (USD)'), { target: { value: '350' } })
  expect(screen.getByRole('status').textContent).toContain('5,00 USD de différence')
  fireEvent.change(screen.getByLabelText('Facture reçue (PDF ou photo)'), { target: { files: [new File(['x'], 'f.pdf', { type: 'application/pdf' })] } })
  fireEvent.submit(screen.getByRole('button', { name: 'Enregistrer et rapprocher' }).closest('form')!)
  // Le refus du rapprochement se lit sur la fiche : la saisie est gardée.
  expect(await screen.findByText('Le total des lignes ne correspond pas.')).toBeTruthy()
  expect(bodiesOf('POST', '/purchasing/invoices')).toEqual([{
    supplier_id: 'f1', currency: 'USD', supplier_number: 'F-1', invoiced_on: '2026-12-03', due_on: null, total: '350', total_tax: '0', note: '',
    lines: [
      { order_id: 'o1', line_key: 'k1', fee_kind: '', quantity: '8', unit_price: '42.5', tax_id: null },
      { order_id: 'o1', line_key: null, fee_kind: 'transport', unit_price: '5', tax_id: null },
    ],
  }])
  expect(bodiesOf('POST', '/fa1/match')).toEqual([{ version: 2 }])
})

test('un écart se règle par un avoir ou par l’accord d’une autre personne', async () => {
  pointOfSale('/factures-fournisseurs/fa1', ['supplier_invoice.view', 'supplier_invoice.create', 'supplier_invoice.approve'], {
    'GET /api/v1/purchasing/invoices/fa1 @e1': [200, supplierBill],
    'POST /api/v1/purchasing/invoices/fa1/ask @e1': [200, supplierBill],
    'POST /api/v1/purchasing/invoices/fa1/approve @e1': [200, { ...supplierBill, version: 3 }],
  })
  expect(await screen.findByText('Facturé, pas reçu : 84,00 USD')).toBeTruthy()
  // Ce qui n'est pas reçu ne s'accepte pas : seulement un avoir.
  expect(screen.queryByRole('button', { name: 'Demander l’accord d’un responsable' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Bonne à payer' })).toBeNull()
  fireEvent.click(screen.getByLabelText('Demander un avoir de 84,00 USD taxes comprises'))
  expect(screen.getByText('Avec un avoir attendu de 84,00 USD, il reste 336,00 USD à payer.')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Demander l’accord d’un responsable' }))
  await vi.waitFor(() => expect(bodiesOf('POST', '/fa1/ask')).toEqual([{ version: 2, credits: [{ line_id: 'il1', kinds: ['quantite'] }] }]))
  fireEvent.click(screen.getByLabelText('Demander un avoir de 16,00 USD taxes comprises'))
  const approve = screen.getByRole('button', { name: 'Bonne à payer' }) as HTMLButtonElement
  await vi.waitFor(() => expect(approve.disabled).toBe(false))
  fireEvent.click(approve)
  await vi.waitFor(() => expect(bodiesOf('POST', '/fa1/approve')).toEqual([{ version: 2, credits: [{ line_id: 'il1', kinds: ['quantite', 'prix'] }] }]))
})

test('un responsable accepte l’écart, puis le règlement se note', async () => {
  const price = { ...supplierBill, can_accept: true, lines: [{ ...billedLine, gaps: [billedLine.gaps[1]] }] }
  const replies = pointOfSale('/factures-fournisseurs', ['supplier_invoice.view', 'supplier_invoice.accept_variance', 'supplier_invoice.approve'], {
    'GET /api/v1/purchasing/invoices? @e1': [200, { count: 1, next: null, previous: null, results: [{ ...supplierBill, asked: true }] }],
    'GET /api/v1/purchasing/invoices/fa1 @e1': [200, price],
    'POST /api/v1/purchasing/invoices/fa1/accept-variance @e1': [200, price],
    'POST /api/v1/purchasing/invoices/fa1/record-payment @e1': [200, price],
  })
  expect(await screen.findByText('Accord demandé')).toBeTruthy()
  fireEvent.click(screen.getByRole('link', { name: 'F-1' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Accepter l’écart' }))
  fireEvent.change(screen.getByLabelText('Pourquoi accepter cet écart ?'), { target: { value: 'Marché' } })
  replies['GET /api/v1/purchasing/invoices/fa1 @e1'] = [200, { ...price, status: 'bonne_a_payer', version: 3, variance_by: 'Marie T', variance_reason: 'Marché' }]
  fireEvent.click(screen.getAllByRole('button', { name: 'Accepter l’écart' })[1])
  expect(await screen.findByText('Marie T : Marché')).toBeTruthy()
  expect(bodiesOf('POST', '/accept-variance')).toEqual([{ version: 2, reason: 'Marché', credits: [{ line_id: 'il1', kinds: [] }] }])
  fireEvent.click(screen.getByRole('button', { name: 'Noter le règlement' }))
  fireEvent.change(screen.getByLabelText('Réglée le'), { target: { value: '2026-12-20' } })
  fireEvent.change(screen.getByLabelText('Moyen'), { target: { value: 'virement' } })
  fireEvent.click(screen.getAllByRole('button', { name: 'Noter le règlement' })[1])
  await vi.waitFor(() => expect(bodiesOf('POST', '/record-payment')).toEqual([{ version: 3, paid_on: '2026-12-20', method: 'virement', reference: '' }]))
})

test('un achat direct part en un envoi, avec le reçu et la caisse', async () => {
  const bought = { ...purchase, id: 'o5', number: 'BC-5', direct: true, status: 'en_approbation', alerts: [], cash: { register: 'Caisse A', returned: false }, versions: [{ ...orderVersion, status: 'en_approbation' }] }
  const replies = pointOfSale('/commandes-achat/direct', ['purchase_order.view', 'purchase_order.buy_direct', 'goods_receipt.reverse'], {
    ...orderScreen,
    'GET /api/v1/inventory/items @e1': [200, { currency: 'USD', items: [{ ...rice, tracks_expiry: false }], warehouses: [] }],
    'GET /api/v1/purchasing/suppliers?page_size=100&page=1&q= @e1': [200, { count: 1, next: null, previous: null, results: [seller] }],
    'POST /api/v1/purchasing/direct-purchases @e1': [409, { code: 'PEREMPTION_PROCHE', message: 'Périme bientôt : Riz.' }],
    'GET /api/v1/purchasing/orders/o5 @e1': [200, bought],
    'POST /api/v1/purchasing/direct-purchases/o5/cancel @e1': [200, { ...bought, status: 'annulee' }],
  })
  await screen.findByRole('option', { name: 'Bralima' })
  fireEvent.change(screen.getByLabelText('Fournisseur'), { target: { value: 'f1' } })
  fireEvent.change(await screen.findByLabelText('Ajouter un article'), { target: { value: 's1' } })
  fireEvent.click(screen.getByLabelText('Compter en kg'))
  fireEvent.change(screen.getByLabelText('Quantité (kg)'), { target: { value: '3,5' } })
  fireEvent.change(screen.getByLabelText('Prix payé par kg, hors taxe (USD)'), { target: { value: '2' } })
  expect(screen.getByText(/^Total : 7,00/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Photo du reçu'), { target: { files: [new File(['x'], 'recu.jpg', { type: 'image/jpeg' })] } })
  fireEvent.click(screen.getByLabelText('L’argent sort de ma caisse : Caisse A'))
  fireEvent.submit(screen.getByRole('button', { name: 'Enregistrer l’achat' }).closest('form')!)
  const confirm = await screen.findByRole('button', { name: 'Accepter ces dates et enregistrer' })
  replies['POST /api/v1/purchasing/direct-purchases @e1'] = [201, bought]
  fireEvent.click(confirm)
  expect(await screen.findByText('Sorti de la caisse : Caisse A')).toBeTruthy()
  const [first, second] = sentTo('/direct-purchases').map(([, init]) => JSON.parse(String((init!.body as FormData).get('content'))))
  expect(first).toMatchObject({ from_cash: true, confirm_expiry: false, lines: [{ stock_item_id: 's1', by_stock_unit: true, quantity: '3.5', unit_price: '2' }] })
  // Le second envoi est le même achat.
  expect(second).toEqual({ ...first, confirm_expiry: true })
  // Ni bon de commande, ni envoi au fournisseur.
  expect(screen.queryByRole('button', { name: 'Envoyer au fournisseur' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Annuler l’achat' }))
  fireEvent.change(screen.getByLabelText('Motif de l’annulation'), { target: { value: 'Rendu' } })
  fireEvent.click(screen.getByRole('button', { name: 'Annuler l’achat et sortir le stock' }))
  await vi.waitFor(() => expect(bodiesOf('POST', '/o5/cancel')).toEqual([{ version: 3, reason: 'Rendu' }]))
})

test('une livraison attendue s’ouvre au contrôle, sans un second si l’un est en cours', async () => {
  const row = { order_id: 'o1', number: 'BC-1', supplier_name: 'Bralima', due_on: '2026-12-19', late: true, received: 'partielle', checking_id: null }
  pointOfSale('/receptions', ['goods_receipt.view', 'goods_receipt.create'], {
    'GET /api/v1/purchasing/deliveries?q=&page=1 @e1': [200, { count: 2, next: null, previous: null, results: [row, { ...row, order_id: 'o2', number: 'BC-2', checking_id: 'rc9' }] }],
    'GET /api/v1/purchasing/receipts? @e1': [200, { count: 0, next: null, previous: null, results: [] }],
    'POST /api/v1/purchasing/receipts @e1': [201, receipt],
    'GET /api/v1/purchasing/receipts/rc1 @e1': [200, receipt],
  })
  expect((await screen.findByRole('link', { name: 'Reprendre le contrôle de BC-2' })).getAttribute('href')).toBe('/receptions/rc9')
  fireEvent.click(screen.getByRole('button', { name: 'Recevoir une livraison de BC-1' }))
  expect(await screen.findByText('attendu : 2 Sac · Sac de 25 kg')).toBeTruthy()
  expect(bodiesOf('POST', '/receipts')[0]).toMatchObject({ order_id: 'o1', operation_id: expect.any(String) })
})

test('tout conforme se valide d’un geste ; un surplus se demande ou s’accepte', async () => {
  const replies = pointOfSale('/receptions/rc1', ['goods_receipt.view', 'goods_receipt.create'], {
    'GET /api/v1/purchasing/receipts/rc1 @e1': [200, receipt],
    'PATCH /api/v1/purchasing/receipts/rc1 @e1': [200, { ...receipt, version: 2 }],
    'POST /api/v1/purchasing/receipts/rc1/validate @e1': [409, { code: 'TOLERANCE_DEPASSEE', message: 'Plus que la commande : Riz.' }],
    'POST /api/v1/purchasing/receipts/rc1/ask @e1': [200, { ...receipt, version: 3, excess_asked: true }],
  })
  expect(await screen.findByText('Vous avez préparé cette commande : ce sera noté sur la réception.')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Tout est conforme' }))
  expect((screen.getByLabelText('Livré (Sac)') as HTMLInputElement).value).toBe('2')
  fireEvent.change(screen.getByLabelText('Refusé (Sac)'), { target: { value: '0,5' } })
  fireEvent.change(screen.getByLabelText('Pourquoi refuser ?'), { target: { value: 'casse' } })
  fireEvent.click(screen.getByRole('button', { name: 'Valider la réception' }))
  const asking = await screen.findByRole('button', { name: 'Demander l’accord d’un responsable' })
  expect(bodiesOf('PATCH', '/rc1')[0]).toMatchObject({ version: 1, lines: [{ line_key: 'k1', delivered: '2', refused: '0.5', refusal_reason: 'casse', warehouse_id: 'w1' }] })
  expect(bodiesOf('POST', '/validate')[0]).toEqual({ version: 2, confirm_expiry: false })
  // Sans le droit d'accepter, l'écran ne le propose pas.
  expect(screen.queryByLabelText('Pourquoi accepter le surplus ?')).toBeNull()
  replies['GET /api/v1/purchasing/receipts/rc1 @e1'] = [200, { ...receipt, version: 3, excess_asked: true }]
  fireEvent.click(asking)
  expect(await screen.findByText(/Demande envoyée/)).toBeTruthy()
  expect(bodiesOf('POST', '/ask')[0]).toEqual({ version: 2 })
})

test('un responsable accepte le surplus avec sa raison', async () => {
  pointOfSale('/receptions/rc1', ['goods_receipt.view', 'goods_receipt.create', 'goods_receipt.exceed'], {
    'GET /api/v1/purchasing/receipts/rc1 @e1': [200, { ...receipt, lines: [{ ...receiptLine, delivered: '3.000000', accepted: '3.000000' }] }],
    'PATCH /api/v1/purchasing/receipts/rc1 @e1': [200, { ...receipt, version: 2 }],
    'POST /api/v1/purchasing/receipts/rc1/validate @e1': [409, { code: 'TOLERANCE_DEPASSEE', message: 'Plus que la commande : Riz.' }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Valider la réception' }))
  fireEvent.change(await screen.findByLabelText('Pourquoi accepter le surplus ?'), { target: { value: 'Offert' } })
  fireEvent.click(screen.getByRole('button', { name: 'Accepter le surplus et valider' }))
  await vi.waitFor(() => expect(bodiesOf('POST', '/validate')).toHaveLength(2))
  expect(bodiesOf('POST', '/validate')[1]).toEqual({ version: 2, confirm_expiry: false, excess_reason: 'Offert' })
})

test('une réception validée se lit et se contrepasse avec un motif', async () => {
  pointOfSale('/receptions/rc1', ['goods_receipt.view', 'goods_receipt.reverse'], {
    'GET /api/v1/purchasing/receipts/rc1 @e1': [200, {
      ...receipt, number: 'BR-1', status: 'validee', value: '10.00', base_currency: 'USD', order_lines: [], warehouses: [], version: 5,
      lines: [{ ...receiptLine, delivered: '2.000000', refused: '1.000000', accepted: '1.000000', refusal_reason: 'casse', unit_cost: '0.400000', value: '10.00' }],
    }],
    'POST /api/v1/purchasing/receipts/rc1/reverse @e1': [200, receipt],
  })
  expect(await screen.findByText('accepté : 1 Sac · refusé : 1 Sac (cassé) · Sac de 25 kg · Réserve')).toBeTruthy()
  expect(screen.getByText('coût d’entrée : 0,40 USD / kg')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Contrepasser' }))
  fireEvent.change(screen.getByLabelText('Motif de la contrepassation'), { target: { value: 'Mauvais dépôt' } })
  fireEvent.click(screen.getByRole('button', { name: 'Contrepasser la réception' }))
  await vi.waitFor(() => expect(bodiesOf('POST', '/reverse')).toEqual([{ version: 5, reason: 'Mauvais dépôt' }]))
})

const goodsBack = {
  id: 'rt1', number: '', status: 'brouillon', outcome: 'avoir', returned_on: '2026-12-21', receipt_id: 'rc1', receipt_number: 'BR-1', order_id: 'o1', order_number: 'BC-1', supplier_name: 'Bralima', base_currency: 'USD', value: null, note: '',
  delivery_note: 'BL-7', received_on: '2026-12-20', validated_by: '', validated_at: null, reversed_by: '', reversed_at: null, reversal_reason: '', version: 1, lines: [], credits: [], has_credit_note: false,
  offered: [{
    receipt_line_id: 'rl1', label: 'Riz', unit: 'Sac', factor: '25.000000', stock_unit: 'kg', lot: '', expires_on: null, warehouse_id: 'w1', left: '4.000000',
    stocks: [{ id: 'w2', name: 'Bar', quantity: '50.000000' }, { id: 'w1', name: 'Réserve', quantity: '50.000000' }],
  }],
}

test('un retour part de la réception et sort le stock à la validation', async () => {
  const replies = pointOfSale('/receptions/rc1', ['goods_receipt.view', 'supplier_return.view', 'supplier_return.create', 'supplier_invoice.view', 'supplier_invoice.create'], {
    'GET /api/v1/purchasing/receipts/rc1 @e1': [200, { ...receipt, number: 'BR-1', status: 'validee', order_lines: [], warehouses: [], returnable: true }],
    'POST /api/v1/purchasing/returns @e1': [201, goodsBack],
    'GET /api/v1/purchasing/returns/rt1 @e1': [200, goodsBack],
    'PATCH /api/v1/purchasing/returns/rt1 @e1': [200, { ...goodsBack, version: 2 }],
    'POST /api/v1/purchasing/returns/rt1/validate @e1': [409, { code: 'STOCK_INSUFFISANT', message: 'Il ne reste que 50 kg.' }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Faire un retour' }))
  expect(await screen.findByText('au plus 4 Sac · Sac de 25 kg · en stock : 50 kg')).toBeTruthy()
  expect(screen.queryByLabelText('Riz : pourquoi ?')).toBeNull()
  fireEvent.change(screen.getByLabelText('Riz : quantité rendue (Sac)'), { target: { value: '2,5' } })
  fireEvent.change(screen.getByLabelText('Riz : pourquoi ?'), { target: { value: 'qualite' } })
  fireEvent.change(screen.getByLabelText('Riz : prise dans'), { target: { value: 'w2' } })
  fireEvent.click(screen.getByRole('button', { name: 'Valider le retour' }))
  expect(await screen.findByText('Il ne reste que 50 kg.')).toBeTruthy()
  expect(bodiesOf('PATCH', '/returns/rt1')).toEqual([{
    version: 1, returned_on: '2026-12-21', outcome: 'avoir', note: '', lines: [{ receipt_line_id: 'rl1', quantity: '2.5', by_stock_unit: false, reason: 'qualite', warehouse_id: 'w2' }],
  }])
  replies['POST /api/v1/purchasing/returns/rt1/validate @e1'] = [200, goodsBack]
  replies['GET /api/v1/purchasing/returns/rt1 @e1'] = [200, {
    ...goodsBack, number: 'RF-1', status: 'valide', version: 3, offered: [], value: '80.00', validated_by: 'Awa T', validated_at: '2026-12-21T09:00:00Z',
    lines: [{ receipt_line_id: 'rl1', label: 'Riz', unit: 'Sac', factor: '25.000000', stock_unit: 'kg', by_stock_unit: false, quantity: '2.000000', reason: 'qualite', lot: '', expires_on: null, warehouse_id: 'w2', warehouse_name: 'Bar' }],
    credits: [{ invoice_id: 'fa1', invoice_number: 'F-1', currency: 'USD', amount: '80.00', left: '80.00' }],
  }]
  fireEvent.change(screen.getByLabelText('Riz : quantité rendue (Sac)'), { target: { value: '2' } })
  fireEvent.click(screen.getByRole('button', { name: 'Valider le retour' }))
  expect(await screen.findByText('encore attendu : 80,00 USD sur 80,00 USD')).toBeTruthy()
  // La version vient de l'enregistrement qui précède.
  expect(bodiesOf('POST', '/validate')).toEqual([{ version: 2 }, { version: 2 }])
  expect(screen.getByRole('link', { name: 'Saisir l’avoir' }).getAttribute('href')).toBe('/retours-fournisseurs/avoirs/nouveau?invoice=fa1&kind=retour&return=rt1')
})

test('un avoir attendu se saisit sur sa facture, puis se contrôle', async () => {
  const due = [{ kind: 'ecart', return_id: null, return_number: '', amount: '16.00', received: '0.00', left: '16.00' }, { kind: 'retour', return_id: 'rt1', return_number: 'RF-1', amount: '80.00', received: '0.00', left: '80.00' }]
  const note = {
    id: 'av1', supplier_number: 'AV-1', supplier_name: 'Bralima', credited_on: '2026-12-22', status: 'saisi', kind: 'retour', invoice_id: 'fa1', invoice_number: 'F-1', return_id: 'rt1', return_number: 'RF-1', currency: 'USD', total: '80.00',
    total_tax: '0.00', note: '', file_type: '', entered_by: 'Awa T', approved_by: '', approved_at: null, version: 1,
  }
  const replies = pointOfSale('/retours-fournisseurs?tab=expected', ['supplier_return.view', 'supplier_invoice.view', 'supplier_invoice.create', 'supplier_invoice.approve'], {
    'GET /api/v1/purchasing/credit-notes/expected @e1': [200, [awaitedCredit]],
    'GET /api/v1/purchasing/invoices/fa1 @e1': [200, { ...supplierBill, status: 'bonne_a_payer', expected_credits: due }],
    'POST /api/v1/purchasing/credit-notes @e1': [201, note],
    'GET /api/v1/purchasing/credit-notes/av1 @e1': [200, note],
    'POST /api/v1/purchasing/credit-notes/av1/approve @e1': [200, note],
  })
  expect(await screen.findByText('80,00 USD à recevoir')).toBeTruthy()
  fireEvent.click(screen.getByRole('link', { name: 'Saisir l’avoir de Bralima : Retour RF-1, facture F-1' }))
  // Le montant suit ce qui est attendu.
  const total = await screen.findByLabelText('Total taxes comprises (USD)') as HTMLInputElement
  expect(total.value).toBe('80')
  fireEvent.change(screen.getByLabelText('Pourquoi cet avoir'), { target: { value: 'ecart|' } })
  expect(total.value).toBe('16')
  fireEvent.change(screen.getByLabelText('Pourquoi cet avoir'), { target: { value: 'retour|rt1' } })
  fireEvent.change(screen.getByLabelText('Numéro de l’avoir'), { target: { value: 'AV-1' } })
  fireEvent.change(screen.getByLabelText('Date de l’avoir'), { target: { value: '2026-12-22' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  const approve = await screen.findByRole('button', { name: 'Contrôler l’avoir' })
  expect(bodiesOf('POST', '/credit-notes')).toEqual([{ invoice_id: 'fa1', kind: 'retour', return_id: 'rt1', supplier_number: 'AV-1', credited_on: '2026-12-22', total: '80', total_tax: '0', note: '' }])
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  replies['GET /api/v1/purchasing/credit-notes/av1 @e1'] = [200, { ...note, status: 'controle', approved_by: 'Marie T', approved_at: '2026-12-22T09:00:00Z', version: 2 }]
  fireEvent.click(approve)
  expect(await screen.findByText('Marie T')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Modifier' })).toBeNull()
})

// Comptabilité.
const books = {
  legal_entity: 'Groupe SARL', currency: 'CDF', establishments: ['Hôtel'], today: '2026-03-10', accounts: 0, journals: 7,
  ledger: { id: 'g1', framework: 'ohada', status: 'preparation', activated_at: null, version: 1 },
  checks: [{ code: 'PLAN_VIDE', blocking: true, detail: '' }],
}
const bookPeriod = {
  id: 'p1', number: 1, kind: 'mois', starts_on: '2026-01-01', ends_on: '2026-01-31', status: 'ouverte', closed_at: null, closed_by: '', justifications: {},
  needs_review: false, reopen_reason: '', reopen_requested_at: null, reopen_requested_by: '', requested_by_me: false, version: 2,
}
const bookYear = { id: 'y1', starts_on: '2026-01-01', ends_on: '2026-12-31', kept_from: '2026-01-01', status: 'ouvert', periods: [bookPeriod] }

test('le dossier s’ouvre, se prépare et ne s’active pas sans plan', async () => {
  const replies = pointOfSale('/comptabilite', ['account.view', 'ledger.manage', 'period.view'], {
    'GET /api/v1/accounting/ledger @e1': [200, { ...books, ledger: null, checks: [] }],
    'GET /api/v1/accounting/fiscal-years @e1': [200, []],
    'POST /api/v1/accounting/ledger @e1': [201, books],
    'POST /api/v1/accounting/fiscal-years @e1': [201, [bookYear]],
  })
  const button = await screen.findByRole('button', { name: 'Ouvrir le dossier' })
  replies['GET /api/v1/accounting/ledger @e1'] = [200, books]
  fireEvent.click(button)
  expect(await screen.findByText('Le plan de comptes est vide.')).toBeTruthy()
  expect((screen.getByRole('button', { name: 'Activer le dossier' }) as HTMLButtonElement).disabled).toBe(true)
  // Une reprise en juillet : l'exercice reste l'année civile.
  fireEvent.change(await screen.findByLabelText('Premier mois tenu dans Nodinno'), { target: { value: '2026-07' } })
  fireEvent.click(screen.getByRole('button', { name: 'Créer l’exercice' }))
  await waitFor(() => expect(sentTo('/fiscal-years').length).toBe(1))
  expect(JSON.parse(String(sentTo('/fiscal-years')[0][1]?.body))).toEqual({ starts_on: '2026-01-01', kept_from: '2026-07-01' })
})

test('fermer un mois demande de justifier chaque avertissement', async () => {
  pointOfSale('/exercices', ['period.view', 'period.close'], {
    'GET /api/v1/accounting/ledger @e1': [200, { ...books, ledger: { ...books.ledger, status: 'actif' } }],
    'GET /api/v1/accounting/fiscal-years @e1': [200, [bookYear]],
    'GET /api/v1/accounting/periods/p1/checks @e1': [200, [{ code: 'ETABLISSEMENT_SANS_MODULE', blocking: false, detail: 'Annexe' }]],
    'POST /api/v1/accounting/periods/p1/close @e1': [200, [bookYear]],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Fermer janvier 2026' }))
  expect(await screen.findByText(/Comptabilité non activée dans : Annexe/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'Fermée' } })
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer la fermeture' }))
  await waitFor(() => expect(sentTo('/periods/p1/close').length).toBe(1))
  expect(JSON.parse(String(sentTo('/periods/p1/close')[0][1]?.body))).toEqual({ version: 2, justifications: { ETABLISSEMENT_SANS_MODULE: 'Fermée' } })
})

test('qui demande une réouverture ne peut pas l’accorder', async () => {
  const asked = { ...bookPeriod, status: 'fermee', closed_at: '2026-02-03T10:00:00Z', closed_by: 'Ada', reopen_reason: 'Oubli', reopen_requested_at: '2026-02-04T10:00:00Z', reopen_requested_by: 'Ada', requested_by_me: true }
  pointOfSale('/exercices', ['period.view', 'period.reopen'], {
    'GET /api/v1/accounting/ledger @e1': [200, { ...books, ledger: { ...books.ledger, status: 'actif' } }],
    'GET /api/v1/accounting/fiscal-years @e1': [200, [{ ...bookYear, periods: [asked] }]],
  })
  expect(await screen.findByText('Une autre personne doit donner son accord.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Accorder et rouvrir' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Retirer ma demande' })).toBeTruthy()
})

const inService = { ...books, places: [{ id: 'e1', name: 'Hôtel' }], ledger: { ...books.ledger, status: 'actif' } }
const bookAccount = {
  id: 'a1', number: '6054', label: 'Fournitures', is_standard: true, nature: 'charge', is_control: false, is_matchable: false, is_reconcilable: false,
  is_reserved: false, currency: '', required_axes: [], status: 'actif', subdivided: false, version: 1,
}
const writing = {
  'GET /api/v1/accounting/ledger @e1': [200, inService],
  'GET /api/v1/accounting/entries/setup @e1': [200, {
    active: true, currency: 'USD', decimals: 2, today: '2026-03-10', establishments: [{ id: 'e1', name: 'Hôtel' }], currencies: ['USD'],
    periods: [], drafts: 2, submitted: 1, oldest_days: 20, late: true,
  }],
  'GET /api/v1/accounting/accounts @e1': [200, [bookAccount, { ...bookAccount, id: 'a2', number: '571', label: 'Caisse' }, { ...bookAccount, id: 'a3', number: '60', label: 'Achats', subdivided: true }]],
  'GET /api/v1/accounting/journals @e1': [200, [{ id: 'j1', code: 'OD', label: 'Opérations diverses', type: 'operations_diverses', account_id: null, account_number: null, account_label: null, auto_validate: false, status: 'actif', version: 1 }]],
  'GET /api/v1/accounting/departments @e1': [200, [{ id: 'd1', code: 'ADM', label: 'Administration', status: 'actif', version: 1 }]],
} satisfies Record<string, Reply>
const bookEntry = {
  id: 'w1', reference: 'OD-B1', status: 'brouillard', origin: 'manuelle', journal_id: 'j1', journal: 'Opérations diverses', entry_date: '2026-03-10', inventory: false,
  document_date: '2026-03-10', document_number: 'F-77', label: 'Papier', reverses_on: null, reason: '', reason_back: '', currency: 'USD', total: '100.00',
  created_by: 'Ada', edited_by: 'Ada', validated_by: '', validated_at: null, hash: '', is_late: false, needs_other: true, proof_missing: false, files: [], linked: [], version: 1,
  lines: [
    { account_id: 'a1', account_number: '6054', account_label: 'Fournitures', third_party_id: null, third_party: '', establishment_id: 'e1', establishment: 'Hôtel', department_id: 'd1', department: 'Administration', label: '', debit: '100.00', credit: '0.00', currency: '', original_amount: null, rate: null, rate_date: null, due_on: null },
    { account_id: 'a2', account_number: '571', account_label: 'Caisse', third_party_id: null, third_party: '', establishment_id: 'e1', establishment: 'Hôtel', department_id: null, department: '', label: '', debit: '0.00', credit: '100.00', currency: '', original_amount: null, rate: null, rate_date: null, due_on: null },
  ],
}
const fill = (label: string, value: string, index = 0) => fireEvent.change(screen.getAllByLabelText(label)[index], { target: { value } })

test('une écriture se saisit au clavier et ne part qu’équilibrée et complète', async () => {
  localStorage.clear()
  pointOfSale('/ecritures/nouvelle', ['journal_entry.view', 'journal_entry.create'], {
    ...writing, 'POST /api/v1/accounting/entries @e1': [201, bookEntry], 'GET /api/v1/accounting/entries/w1 @e1': [200, bookEntry],
  })
  await screen.findByLabelText('Libellé')
  fill('Libellé', 'Papier')
  fill('Compte', '6054')
  fill('Débit', '1 000,50')
  expect(screen.getByText(/^Manque 1.000,50 au crédit$/)).toBeTruthy()
  // Une saisie incomplète survit à la fermeture de l'écran.
  expect(Object.keys(localStorage).some((key) => key.startsWith('nodinno.entry.'))).toBe(true)
  const account = screen.getAllByLabelText('Compte')[1]
  fireEvent.keyDown(account, { key: 'Enter' })
  expect(document.activeElement).toBe(screen.getAllByLabelText('Libellé de la ligne')[1])
  fill('Compte', 'caisse', 1)
  fireEvent.keyDown(account, { key: 's', altKey: true })
  expect((screen.getAllByLabelText('Crédit')[1] as HTMLInputElement).value).toBe('1000,50')
  const save = screen.getByRole('button', { name: 'Enregistrer en brouillard' })
  fireEvent.click(save)
  expect(screen.getByText('Ligne 1 : choisissez un service')).toBeTruthy()
  expect(sentTo('/accounting/entries').length).toBe(0)
  fill('Service', 'd1')
  fireEvent.click(save)
  await waitFor(() => expect(sentTo('/accounting/entries').length).toBe(1))
  const body = JSON.parse(String(sentTo('/accounting/entries')[0][1]?.body))
  expect(body.lines.map((l: Record<string, unknown>) => [l.account_id, l.department_id, l.debit, l.credit])).toEqual([['a1', 'd1', '1000.5', null], ['a2', null, null, '1000.5']])
  expect(await screen.findByRole('heading', { name: 'OD-B1' })).toBeTruthy()
  expect(Object.keys(localStorage).some((key) => key.startsWith('nodinno.entry.'))).toBe(false)
})

test('l’auteur demande la validation, une autre personne valide', async () => {
  const replies = pointOfSale('/ecritures/w1', ['journal_entry.view', 'journal_entry.edit', 'journal_entry.validate'], {
    ...writing, 'GET /api/v1/accounting/entries/w1 @e1': [200, bookEntry], 'POST /api/v1/accounting/entries/w1/submit @e1': [200, bookEntry],
    'POST /api/v1/accounting/entries/w1/validate @e1': [200, bookEntry],
  })
  const ask = await screen.findByRole('button', { name: 'Demander la validation' })
  expect(screen.queryByRole('button', { name: 'Valider' })).toBeNull()
  replies['GET /api/v1/accounting/entries/w1 @e1'] = [200, { ...bookEntry, status: 'a_approuver', needs_other: false, version: 2 }]
  fireEvent.click(ask)
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.click(await screen.findByRole('button', { name: 'Valider' }))
  await waitFor(() => expect(sentTo('/w1/validate').length).toBe(1))
  expect(JSON.parse(String(sentTo('/w1/validate')[0][1]?.body))).toEqual({ version: 2 })
})

test('annuler une écriture validée demande un motif', async () => {
  const booked = { ...bookEntry, status: 'validee', reference: 'OD-2026-000001', hash: 'abc', needs_other: false }
  pointOfSale('/ecritures/w1', ['journal_entry.view', 'journal_entry.correct'], {
    ...writing, 'GET /api/v1/accounting/entries/w1 @e1': [200, booked], 'POST /api/v1/accounting/entries/w1/correct @e1': [200, booked],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Corriger' }))
  fireEvent.click(await screen.findByLabelText(/Annuler seulement/))
  fill('Motif de la correction', 'Doublon')
  fireEvent.click(screen.getByRole('button', { name: 'Annuler l’écriture' }))
  await waitFor(() => expect(sentTo('/w1/correct').length).toBe(1))
  expect(JSON.parse(String(sentTo('/w1/correct')[0][1]?.body))).toEqual({ version: 1, reason: 'Doublon', exact: null })
})

test('la validation groupée dit ce qui a été refusé', async () => {
  const row = { id: 'w1', reference: 'OD-B1', status: 'brouillard', origin: 'manuelle', journal_code: 'OD', entry_date: '2026-03-10', document_number: '', label: 'Papier', total: '100.00', created_by: 'Ada', file_count: 0 }
  pointOfSale('/ecritures', ['journal_entry.view', 'journal_entry.validate'], {
    ...writing, 'GET /api/v1/accounting/entries?page=1 @e1': [200, { count: 1, next: null, previous: null, results: [row] }],
    'POST /api/v1/accounting/entries/validate @e1': [200, [{ id: 'w1', reference: 'OD-B1', message: 'Joignez le justificatif.' }]],
  })
  expect(await screen.findByText('La plus ancienne attend depuis 20 jours.')).toBeTruthy()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.click(screen.getByLabelText('Choisir OD-B1'))
  fireEvent.click(screen.getByRole('button', { name: 'Valider 1 écriture' }))
  expect(await screen.findByText('Joignez le justificatif.')).toBeTruthy()
  expect(screen.getByText('Aucune écriture validée')).toBeTruthy()
})

const piece = {
  id: 's1', module: 'socle', kind: 'invoice.issued', number: 'F-12', label: 'Facture F-12', customer: 'Ada', establishment: 'Hôtel', day: '2026-03-10', amount: '116.00', currency: 'USD',
  status: 'en_anomalie', code: 'REGLE_ABSENTE', reason: 'Aucune règle pour « spa ».', entry_id: null, entry_reference: '', grouped: false, late: false, received_at: '2026-03-10T10:00:00Z', version: 1,
}
const pieces = {
  'GET /api/v1/accounting/ledger @e1': [200, inService],
  'GET /api/v1/accounting/source-documents/summary @e1': [200, {
    active: true, waiting: 3, booked: 1, anomalies: 1, discarded: 0, late: 0, drafts: 2, reasons: [{ code: 'REGLE_ABSENTE', reason: 'Aucune règle pour « spa ».', count: 1 }],
    control: [{ day: '2026-03-10', module: 'socle', currency: 'USD', published: 2, published_total: '232.00', received: 1, received_total: '116.00' }],
  }],
  'GET /api/v1/accounting/source-documents?page=1 @e1': [200, { count: 2, next: null, previous: null, results: [piece, { ...piece, id: 's2', number: 'F-11', label: 'Facture F-11', status: 'comptabilisee', code: '', reason: '', entry_id: 'w1', entry_reference: 'VE-B1' }] }],
} satisfies Parameters<typeof pointOfSale>[2]

test('une anomalie se rejoue ou s’écarte avec un motif', async () => {
  pointOfSale('/pieces-comptables', ['posting_rule.view', 'source_document.replay', 'source_document.discard', 'journal_entry.view'], {
    ...pieces,
    'POST /api/v1/accounting/source-documents/replay @e1': [200, { replayed: 1, booked: 0, failed: 1 }],
    'POST /api/v1/accounting/source-documents/discard @e1': [200, { discarded: 1 }],
  })
  expect(await screen.findByText('1 anomalie')).toBeTruthy()
  expect(screen.getByRole('link', { name: 'VE-B1' }).getAttribute('href')).toBe('/ecritures/w1')
  expect(screen.getByText('Écart')).toBeTruthy()
  // Une pièce comptée ne se choisit pas.
  expect(screen.queryByLabelText('Choisir Facture F-11')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Rejouer les anomalies' }))
  expect(await screen.findByText('Traitées : 0. Toujours en anomalie : 1.')).toBeTruthy()
  fireEvent.click(screen.getByLabelText('Choisir Facture F-12'))
  fireEvent.click(screen.getByRole('button', { name: 'Écarter 1 pièce' }))
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'Déjà comptée' } })
  fireEvent.click(screen.getByRole('button', { name: 'Écarter' }))
  await waitFor(() => expect(sentTo('/source-documents/discard').length).toBe(1))
  expect(JSON.parse(String(sentTo('/source-documents/discard')[0][1]?.body))).toEqual({ ids: ['s1'], reason: 'Déjà comptée' })
})

const ruleLine = { side: 'debit', source: 'fixe', account_id: 'a2', account_number: '571', account_label: 'Caisse', wanted: '', amount: 'montant', department_id: null, department: '', third_party_id: null, third_party: '' }
const ruleVersion = { number: 2, status: 'testee', valid_from: '2026-03-10', valid_to: null, edited_by: 'Ada', mine: true, published_by: '', published_at: null, incomplete: false, lines: [ruleLine, { ...ruleLine, side: 'credit', account_id: null, account_number: '', account_label: '', wanted: '702' }], version: 4 }
const rule = { id: 'r1', kind: 'sale', kind_label: 'Vente facturée, hors taxe', establishment_id: null, establishment: '', family: 'spa', tax: '', method: '', versions: [ruleVersion] }
const ruling = {
  'GET /api/v1/accounting/ledger @e1': [200, inService],
  'GET /api/v1/accounting/accounts @e1': writing['GET /api/v1/accounting/accounts @e1'],
  'GET /api/v1/accounting/departments @e1': writing['GET /api/v1/accounting/departments @e1'],
  'GET /api/v1/accounting/posting-rules/setup @e1': [200, {
    kinds: [{ code: 'sale', label: 'Vente facturée, hors taxe', conditions: ['family'], uses_method: false, uses_counter: false, natures: false, single: false }],
    families: [{ code: 'spa', name: 'Spa' }], natures: ['marchandises'], unsorted: 0, taxes: [], methods: ['especes'], start: '2026-01-01',
  }],
  'GET /api/v1/accounting/stock-families @e1': [200, []],
  'GET /api/v1/accounting/posting-rules @e1': [200, [rule]],
} satisfies Parameters<typeof pointOfSale>[2]

test('une règle se corrige, et son auteur ne la publie pas', async () => {
  const saved = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'PATCH')
  pointOfSale('/regles-imputation', ['posting_rule.view', 'posting_rule.edit', 'posting_rule.publish'], { ...ruling, 'PATCH /api/v1/accounting/posting-rules/r1 @e1': [200, rule] })
  expect(await screen.findByText('Vous avez écrit cette règle : une autre personne doit la publier.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /^Publier : / })).toBeNull()
  expect(screen.getByText('compte 702 absent du plan ou subdivisé')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Modifier : Vente facturée, hors taxe, Spa' }))
  fill('Compte', '9999', 1)
  expect(screen.getByText('Compte introuvable')).toBeTruthy()
  fill('Compte', '6054 Fournitures', 1)
  fill('Service', 'd1')
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer le brouillon' }))
  await waitFor(() => expect(saved().length).toBe(1))
  expect(JSON.parse(String(saved()[0][1]?.body))).toEqual({
    version: 4, valid_from: '2026-03-10', lines: [
      { side: 'debit', source: 'fixe', amount: 'montant', account_id: 'a2', department_id: null, third_party_id: null },
      { side: 'credit', source: 'fixe', amount: 'montant', account_id: 'a1', department_id: 'd1', third_party_id: null },
    ],
  })
})

test('l’essai d’une règle montre l’écriture avant et après', async () => {
  const line = { account_number: '571', account_label: 'Caisse', department: '', third_party: '', debit: '116.00', credit: '0.00' }
  pointOfSale('/regles-imputation', ['posting_rule.view', 'posting_rule.edit'], {
    ...ruling,
    'POST /api/v1/accounting/posting-rules/r1/test @e1': [200, [{ document_id: 's1', label: 'Facture F-12', day: '2026-03-10', changed: true, before: { lines: [], message: 'Aucune règle.' }, after: { lines: [line], message: '' } }]],
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Tester : / }))
  expect(await screen.findByText('Aujourd’hui')).toBeTruthy()
  expect(screen.getByText('Aucune règle.')).toBeTruthy()
  expect(screen.getByText('116,00')).toBeTruthy()
})

test('la balance montre le brouillard à part', async () => {
  const zero = { opening_debit: '0.00', opening_credit: '0.00', debit: '0.00', credit: '0.00', closing_debit: '0.00', closing_credit: '0.00', draft_debit: '0.00', draft_credit: '0.00' }
  pointOfSale('/balance', ['accounting_report.view'], {
    ...writing, 'GET /api/v1/accounting/reports/balance?start=2026-01-01&end=2026-03-10 @e1': [200, {
      currency: 'USD', prior_result: '0.00', totals: { ...zero, debit: '50.00', draft_debit: '7.00' },
      rows: [{ ...zero, account_id: 'a1', third_party_id: null, number: '6054', code: '', label: 'Fournitures', debit: '50.00', closing_debit: '50.00', draft_debit: '7.00' }],
    }],
  })
  expect(await screen.findByText('Brouillard débit')).toBeTruthy()
  expect(screen.getByRole('link', { name: '6054' }).getAttribute('href')).toContain('/grand-livre/a1?start=2026-01-01&end=2026-03-10')
  expect(screen.queryByRole('button', { name: 'Télécharger' })).toBeNull()
})

// États financiers et clôture informatique (lot C-L6).

const figureRow = { code: 'BS', label: 'Banques', kind: 'poste', gross: '1300.00', depreciation: '0.00', amount: '1300.00', previous: null, accounts: [{ account_id: 'a1', number: '521', label: 'Banque', amount: '1300.00' }] }
const financials = {
  currency: 'USD', start: '2026-01-01', end: '2026-03-10', final: false, table_number: 2, drafts: 1, problems: [],
  assets: [figureRow, { ...figureRow, code: 'BB', label: 'Stocks', gross: '0.00', amount: '0.00', accounts: [] }], liabilities: [], income: [],
}
const FINANCIALS = 'GET /api/v1/accounting/reports/statements?start=2026-01-01&end=2026-03-10 @e1'

test('un poste du bilan s’ouvre sur ses comptes', async () => {
  pointOfSale('/etats-financiers', ['accounting_report.view'], { ...writing, [FINANCIALS]: [200, financials] })
  expect(await screen.findByText('Provisoire')).toBeTruthy()
  expect(screen.getByText('1 écriture en brouillard n’est pas comptée.')).toBeTruthy()
  expect(screen.queryByText('BB Stocks')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'BS Banques' }))
  expect(screen.getByRole('link', { name: '521' }).getAttribute('href')).toBe('/grand-livre/a1?start=2026-01-01&end=2026-03-10')
  fireEvent.click(screen.getByRole('button', { name: 'Afficher les postes vides' }))
  expect(screen.getByText('BB Stocks')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Télécharger les états en PDF' })).toBeNull()
})

test('qui prépare la table de correspondance ne la publie pas', async () => {
  const draft = { id: 't1', number: 1, status: 'brouillon', source: 'proposition', items: [], prepared_by: 'Ada', prepared_by_me: true, published_at: null, published_by: '', uncovered: ['21'], version: 1 }
  pointOfSale('/etats-financiers?view=table', ['accounting_report.view', 'posting_rule.edit', 'posting_rule.publish'], {
    ...writing, 'GET /api/v1/accounting/statement-tables @e1': [200, { published: null, draft }],
  })
  expect(await screen.findByText('Une autre personne doit la publier.')).toBeTruthy()
  expect(screen.getByText('Comptes sans poste')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Publier' })).toBeNull()
})

test('clôturer définitivement demande de taper la période', async () => {
  const pending = { id: 's1', through: '01/2026', through_id: 'p1', status: 'demandee', requested_at: '2026-02-04T10:00:00Z', requested_by: 'Ada', requested_by_me: false, sealed_at: null, sealed_by: '', hash: '', entries: 0, books: [], version: 1 }
  const situation = { deadline: { period: '01/2026', due_on: '2026-06-30', soon: true, late: false }, pending, seals: [] }
  pointOfSale('/exercices', ['period.view', 'period.seal'], {
    'GET /api/v1/accounting/ledger @e1': [200, inService],
    'GET /api/v1/accounting/fiscal-years @e1': [200, [{ ...bookYear, periods: [{ ...bookPeriod, status: 'fermee' }] }]],
    'GET /api/v1/accounting/seals @e1': [200, situation],
    'POST /api/v1/accounting/seals/s1/confirm @e1': [200, { ...situation, pending: null }],
  })
  const confirm = await screen.findByRole('button', { name: 'Clôturer définitivement' }) as HTMLButtonElement
  expect(confirm.disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('Tapez 01/2026 pour confirmer'), { target: { value: '01/2026' } })
  expect(confirm.disabled).toBe(false)
  fireEvent.click(confirm)
  await waitFor(() => expect(sentTo('/seals/s1/confirm').length).toBe(1))
  expect(JSON.parse(String(sentTo('/seals/s1/confirm')[0][1]?.body))).toEqual({ version: 1 })
})

// Lettrage, balance âgée et reprise des soldes (lot C-L4).

const openLine = {
  id: 'l1', entry_id: 'w1', reference: 'VE-2026-000001', entry_date: '2026-03-01', document_number: 'F1', label: 'Facture F1', establishment: 'Hôtel', due_on: null,
  side: 'debit', amount: '100.00', left: '100.00', currency: '', left_original: null,
}
const paidLine = { ...openLine, id: 'l2', entry_id: 'w2', reference: 'CA-2026-000001', document_number: 'R1', label: 'Encaissement R1', side: 'credit', amount: '60.00', left: '60.00' }
const party = '/lettrage?account=a1&third_party=t1'
const openLines = {
  currency: 'USD', tolerance: '0.00', account_number: '411', account_label: 'Clients', code: 'C1', name: 'Société X', truncated: false, lines: [openLine, paidLine],
  proposals: [{ reason: 'reference', line_ids: ['l1', 'l2'], currency: '', gap: '40.00' }],
}
const matched = {
  id: 'm1', letters: 'A', account_number: '411', third_party: 'Société X', origin: 'manuel', settled_on: '2026-03-02', gap_entry_id: null, created_at: '2026-03-02T10:00:00Z', created_by: 'Ada',
  undone_at: null, undone_by: '', undone_reason: '', parts: [
    { entry_id: 'w1', reference: 'VE-2026-000001', entry_date: '2026-03-01', label: 'Facture F1', amount: '60.00', whole: false },
    { entry_id: 'w2', reference: 'CA-2026-000001', entry_date: '2026-03-02', label: 'Encaissement R1', amount: '-60.00', whole: true },
  ],
}
const matchingReplies = (lines: unknown, groups: unknown[] = []) => ({
  ...writing,
  'GET /api/v1/accounting/matchings/open-lines?account=a1&third_party=t1 @e1': [200, lines],
  'GET /api/v1/accounting/matchings?account=a1&third_party=t1&page=1 @e1': [200, { count: groups.length, next: null, previous: null, results: groups }],
}) as Record<string, Reply>

test('une proposition se coche, puis se lettre en partie', async () => {
  pointOfSale(party, ['third_party.view', 'third_party.match'], {
    ...matchingReplies(openLines), 'POST /api/v1/accounting/matchings @e1': [201, matched],
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Même référence : 60,00.USD \(2 lignes\)$/ }))
  // Déséquilibré : on ne peut pas tout solder, ni passer un écart sans seuil.
  expect(screen.queryByRole('button', { name: 'Lettrer' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Solder avec l’écart' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Lettrer en partie' }))
  expect(await screen.findByText('Lettrage A fait.')).toBeTruthy()
  expect(JSON.parse(String(sentTo('/matchings')[0][1]?.body))).toEqual({ line_ids: ['l1', 'l2'], mode: 'partiel' })
})

test('des lignes en devise se compensent dans cette devise, avec leur écart de change', async () => {
  const euros = [
    { ...openLine, amount: '200.00', left: '200.00', currency: 'EUR', left_original: '100.00' },
    { ...paidLine, amount: '210.00', left: '210.00', currency: 'EUR', left_original: '100.00' },
  ]
  pointOfSale(party, ['third_party.view', 'third_party.match'], matchingReplies({ ...openLines, lines: euros, proposals: [] }))
  for (const box of await screen.findAllByRole('checkbox')) fireEvent.click(box)
  expect(screen.getByText(/écart de change de 10,00.USD/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Lettrer' })).toBeTruthy()
})

test('un petit écart ne se solde que sous le seuil, après confirmation', async () => {
  const lines = [openLine, { ...paidLine, amount: '98.00', left: '98.00' }]
  pointOfSale(party, ['third_party.view', 'third_party.match'], {
    ...matchingReplies({ ...openLines, tolerance: '2.00', lines, proposals: [] }), 'POST /api/v1/accounting/matchings @e1': [201, matched],
  })
  for (const box of await screen.findAllByRole('checkbox')) fireEvent.click(box)
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.click(screen.getByRole('button', { name: 'Solder avec l’écart' }))
  await waitFor(() => expect(sentTo('/matchings').length).toBe(1))
  expect(confirm).toHaveBeenCalled()
  expect(JSON.parse(String(sentTo('/matchings')[0][1]?.body)).mode).toBe('solde')
})

test('délettrer demande un motif ; sans le droit, rien ne se coche', async () => {
  pointOfSale(party, ['third_party.view', 'third_party.unmatch'], {
    ...matchingReplies(openLines, [matched]), 'POST /api/v1/accounting/matchings/m1/undo @e1': [200, { ...matched, undone_at: '2026-03-03T10:00:00Z' }],
  })
  expect(await screen.findByText(/\(en partie\)/)).toBeTruthy()
  expect(screen.queryByRole('checkbox')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Délettrer A' }))
  fill('Motif', 'Mauvaise facture')
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer le délettrage' }))
  await waitFor(() => expect(sentTo('/undo').length).toBe(1))
  expect(JSON.parse(String(sentTo('/undo')[0][1]?.body))).toEqual({ reason: 'Mauvaise facture' })
})

test('le lettrage automatique dit ce qui l’a empêché', async () => {
  pointOfSale('/lettrage', ['third_party.view', 'third_party.match'], {
    ...writing,
    'GET /api/v1/accounting/matchings/waiting @e1': [200, { currency: 'USD', rows: [{ account_id: 'a1', number: '411', label: 'Clients', third_party_id: 't1', code: 'C1', name: 'Société X', debits: 1, credits: 1, debit: '100.00', credit: '60.00' }] }],
    'POST /api/v1/accounting/matchings/auto @e1': [200, { matched: 2, blocked: [{ message: 'Aucune règle publiée.', count: 1 }] }],
  })
  expect((await screen.findByRole('link', { name: 'Société X' })).getAttribute('href')).toBe('/lettrage?account=a1&third_party=t1')
  fireEvent.click(screen.getByRole('button', { name: 'Lettrer automatiquement' }))
  expect(await screen.findByText('2 lettrages faits.')).toBeTruthy()
  expect(screen.getByText('1 lettrage en attente : Aucune règle publiée.')).toBeTruthy()
})

const bankLines = [
  { id: 'b1', date: '2026-03-02', amount: '30.00', reference: 'VIR-42', label: 'Client X', note: '', opening: false, earlier: false },
  { id: 'b2', date: '2026-03-03', amount: '-3.00', reference: 'F1', label: 'Frais', note: '', opening: false, earlier: false },
]
const bankStatement = {
  id: 'r1', journal_id: 'j1', journal_code: 'BQ', journal_label: 'Banque', name: 'Relevé de mars', currency: 'USD', starts_on: '2026-03-01', ends_on: '2026-03-05',
  opening_balance: '0.00', closing_balance: '27.00', status: 'a_rapprocher', closed_at: null, closed_by: '', version: 1, last: true, truncated: false,
  reconciliation: { bank: '27.00', book: '30.00', gap: '0.00', drafts: 0, bank_lines: [{ ...bankLines[1] }], book_lines: [] },
  bank_lines: bankLines,
  book_lines: [{ id: 'k1', entry_id: 'w1', date: '2026-03-02', reference: 'BQ-2026-000001', document_number: 'VIR-42', label: 'Virement', amount: '30.00' }],
  proposals: [{ reason: 'reference', confidence: 'forte', line_ids: ['b1'], entry_ids: ['k1'] }], pointings: [], fee: { account_id: 'a9', department_id: 's1' },
}
const bankReplies = {
  ...writing, 'GET /api/v1/accounting/bank-statements/r1 @e1': [200, bankStatement],
  'GET /api/v1/accounting/bank-statements/r1/clearing @e1': [200, []],
  'GET /api/v1/accounting/accounts @e1': [200, [{ id: 'a9', number: '631', label: 'Frais bancaires', status: 'actif', subdivided: false, is_control: false }]],
  'GET /api/v1/accounting/departments @e1': [200, [{ id: 's1', code: 'ADM', label: 'Administration', status: 'actif' }]],
} as Record<string, Reply>

test('une proposition coche les deux côtés du relevé, puis se pointe', async () => {
  pointOfSale('/rapprochement-bancaire/r1', ['accounting_report.view', 'bank_statement.manage'], {
    ...bankReplies, 'POST /api/v1/accounting/bank-statements/r1/match @e1': [200, bankStatement],
  })
  fireEvent.click(await screen.findByRole('button', { name: /30,00.USD : même référence, Client X/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Pointer' }))
  await waitFor(() => expect(sentTo('/match').length).toBe(1))
  expect(JSON.parse(String(sentTo('/match')[0][1]?.body))).toEqual({ line_ids: ['b1'], entry_line_ids: ['k1'] })
})

test('un frais du relevé donne son écriture, avec le compte de la règle', async () => {
  pointOfSale('/rapprochement-bancaire/r1', ['accounting_report.view', 'bank_statement.manage'], {
    ...bankReplies, 'POST /api/v1/accounting/bank-statements/r1/entries @e1': [200, bankStatement],
  })
  fireEvent.click(await screen.findByRole('checkbox', { name: /Choisir Frais/ }))
  expect(screen.queryByRole('button', { name: 'Pointer' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Créer l’écriture' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Créer et pointer' }))
  await waitFor(() => expect(sentTo('/entries').length).toBe(1))
  expect(JSON.parse(String(sentTo('/entries')[0][1]?.body))).toEqual({
    line_id: 'b2', label: 'Frais', parts: [{ account_id: 'a9', department_id: 's1', amount: '-3' }],
  })
})

test('arrêter un état demande une explication par opération en suspens', async () => {
  pointOfSale('/rapprochement-bancaire/r1', ['accounting_report.view', 'bank_statement.manage'], {
    ...bankReplies, 'POST /api/v1/accounting/bank-statements/r1/close @e1': [200, bankStatement],
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.change(await screen.findByLabelText(/^Explication :/), { target: { value: 'À réclamer' } })
  fireEvent.click(screen.getByRole('button', { name: 'Arrêter l’état' }))
  await waitFor(() => expect(sentTo('/close').length).toBe(1))
  expect(JSON.parse(String(sentTo('/close')[0][1]?.body))).toEqual({ version: 1, notes: [{ line_id: 'b2', note: 'À réclamer' }] })
})

test('sans le droit de rapprocher, le relevé se lit seulement', async () => {
  pointOfSale('/rapprochement-bancaire/r1', ['accounting_report.view'], bankReplies)
  expect(await screen.findByText('Client X')).toBeTruthy()
  expect(screen.queryByRole('checkbox')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Arrêter l’état' })).toBeNull()
})

test('un relevé s’importe avec ses colonnes, le modèle gardé d’abord', async () => {
  const account = { journal_id: 'j1', code: 'BQ', label: 'Banque', type: 'banque', account_id: 'a5', account_number: '521', currency: 'USD', balance: '30.00', bank: '', hint: '', waiting: 0, statement: null, till: null, till_gap: null }
  pointOfSale('/rapprochement-bancaire', ['accounting_report.view', 'bank_statement.manage'], {
    ...bankReplies,
    'GET /api/v1/accounting/treasury @e1': [200, { currency: 'USD', accounts: [account], clearing: [{ account_id: 'a6', number: '515', label: 'Cartes', balance: '91.20' }] }],
    'POST /api/v1/accounting/treasury/accounts/j1/read @e1': [200, { header_row: 1, header: ['Jour', 'Montant'], sample: [['02/03/2026', '30']], columns: { amount: 'Montant' }, template: { columns: { date: 'Jour', amount: 'Montant' }, header_row: 1, month_first: false } }],
    'POST /api/v1/accounting/bank-statements @e1': [201, bankStatement],
  })
  expect(await screen.findByRole('link', { name: '515 Cartes' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Importer un relevé de Banque' }))
  fireEvent.change(screen.getByLabelText('Fichier du relevé (CSV)'), { target: { files: [new File(['x'], 'r.csv')] } })
  expect(((await screen.findByLabelText('Date')) as HTMLSelectElement).value).toBe('Jour')
  fireEvent.change(screen.getByLabelText('Solde final (USD)'), { target: { value: '27,50' } })
  fireEvent.click(screen.getByRole('button', { name: 'Importer' }))
  expect(await screen.findByText('Client X')).toBeTruthy()
  const form = sentTo('/bank-statements').find(([, init]) => init?.method === 'POST')![1]!.body as FormData
  expect(form.get('closing')).toBe('27.5')
  expect(form.get('opening')).toBeNull()
  expect(JSON.parse(String(form.get('template')))).toEqual({ columns: { date: 'Jour', amount: 'Montant' }, header_row: 1, month_first: false })
})

test('la déclaration de taxe demande l’explication d’un écart avant de s’arrêter', async () => {
  const line = { account_number: '4431', account_label: 'TVA', code: 'TVA16', rate: '16.0000', base: '100.00', amount: '16.00' }
  const declared = {
    id: 'x1', starts_on: '2026-02-01', ends_on: '2026-02-28', status: 'preparee', due: null, closed_at: null, version: 1, currency: 'USD', entry_id: null, entry_reference: '', note: '', closed_by: '',
    figures: {
      blocks: { facturee: [line], recuperable: [], autre: [] }, collected: '16.00', deductible: '0.00', other: '0.00', carried: '0.00', due: '16.00', waiting: [], drafts: 0,
      checks: { taxes: [{ code: 'TVA16', booked: '16.00', issued: '20.00', gap: '-4.00', agrees: false }], base: '100.00', turnover: '100.00', base_gap: '0.00' },
    },
  }
  pointOfSale('/declarations-taxe', ['accounting_report.view', 'tax_return.manage'], {
    ...writing, 'GET /api/v1/accounting/tax-returns @e1': [200, { currency: 'USD', next_start: '2026-02-01', first: true, rows: [] }],
    'POST /api/v1/accounting/tax-returns @e1': [201, declared], 'GET /api/v1/accounting/tax-returns/x1 @e1': [200, declared],
    'POST /api/v1/accounting/tax-returns/x1/close @e1': [200, declared],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Préparer' }))
  expect(await screen.findByText(/Écart de -4,00.USD/)).toBeTruthy()
  expect(JSON.parse(String(sentTo('/tax-returns').find(([, init]) => init?.method === 'POST')![1]!.body))).toEqual({ starts_on: '2026-02-01', ends_on: '2026-02-28' })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.change(screen.getByLabelText('Explication de l’écart'), { target: { value: 'Relu' } })
  fireEvent.click(screen.getByRole('button', { name: 'Arrêter la déclaration' }))
  await waitFor(() => expect(sentTo('/close').length).toBe(1))
  expect(JSON.parse(String(sentTo('/close')[0][1]!.body))).toEqual({ version: 1, note: 'Relu' })
})

test('la balance âgée classe les retards et mène au lettrage', async () => {
  const amounts = { not_due: '10.00', days_30: '20.00', days_60: '0.00', days_90: '0.00', older: '5.00', unallocated: '-3.00', total: '32.00' }
  pointOfSale('/balance-agee', ['third_party.view'], {
    ...writing, 'GET /api/v1/accounting/reports/aging?side=clients&on=2026-03-10 @e1': [200, {
      currency: 'USD', on: '2026-03-10', drafts: 2, totals: amounts, rows: [{ ...amounts, account_id: 'a1', third_party_id: 't1', number: '411', code: 'C1', name: 'Société X' }],
    }],
  })
  expect((await screen.findByRole('link', { name: 'Société X' })).getAttribute('href')).toBe('/lettrage?account=a1&third_party=t1')
  expect(screen.getByText('2 lignes encore en brouillard ne sont pas comptées ici.')).toBeTruthy()
  expect(screen.getAllByText('-3,00')).toHaveLength(2)
  expect(screen.queryByRole('button', { name: 'Télécharger (CSV)' })).toBeNull()
})

test('la reprise des soldes se contrôle avant de s’importer', async () => {
  const report = {
    day: '2026-01-01', currency: 'USD', accounts: 4, parties: 1, debit: '100.00', credit: '100.00', ready: false, entry_id: null,
    controls: [{ number: '411', balance: '100.00', detail: '90.00', gap: '10.00' }], issues: [{ file: 'tiers', line: 3, number: '411', message: 'date illisible : demain' }],
  }
  const empty = { day: '2026-01-01', currency: 'USD', entry_id: null, reference: '', status: '', total: null }
  const replies = pointOfSale('/comptabilite', ['account.view', 'ledger.manage'], {
    ...writing, 'GET /api/v1/accounting/ledger @e1': [200, { ...inService, checks: [], ledger: { ...inService.ledger, activated_at: '2026-01-02T00:00:00Z' } }],
    'GET /api/v1/accounting/opening @e1': [200, empty], 'POST /api/v1/accounting/opening @e1': [200, report],
  })
  fireEvent.change(await screen.findByLabelText('Balance générale (CSV)'), { target: { files: [new File(['x'], 'b.csv')] } })
  fireEvent.click(screen.getByRole('button', { name: 'Contrôler les fichiers' }))
  expect(await screen.findByText(/Compte 411 : solde 100,00.USD, détail des tiers 90,00.USD, écart 10,00.USD\./)).toBeTruthy()
  expect(screen.getByText(/date illisible/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Importer les soldes' })).toBeNull()
  replies['POST /api/v1/accounting/opening @e1'] = [200, { ...report, ready: true, issues: [], controls: [] }]
  fireEvent.click(screen.getByRole('button', { name: 'Contrôler les fichiers' }))
  const confirm = await screen.findByRole('button', { name: 'Importer les soldes' })
  replies['GET /api/v1/accounting/opening @e1'] = [200, { ...empty, entry_id: 'w9', reference: 'AN-B1', status: 'brouillard', total: '100.00' }]
  fireEvent.click(confirm)
  expect((await screen.findByRole('link', { name: 'AN-B1' })).getAttribute('href')).toBe('/ecritures/w9')
  expect((sentTo('/opening')[2][1]!.body as FormData).get('confirm')).toBe('true')
})

// Lot C-L5 : frais, règlements, natures.

const billing = {
  ...writing,
  'GET /api/v1/accounting/accounts @e1': [200, [{ ...bookAccount, id: 'a5', number: '6222', label: 'Loyers' }, { ...bookAccount, id: 'a2', number: '571', label: 'Caisse' }]],
  'GET /api/v1/accounting/expense-invoices/setup @e1': [200, { active: true, today: '2026-03-10', currency: 'USD', currencies: ['CDF', 'USD'], taxes: [{ code: 'TVA', name: 'TVA 16 %' }] }],
  'GET /api/v1/accounting/creditors?search= @e1': [200, []],
  'GET /api/v1/accounting/creditors?search=S1+SCI+du+Fleuve @e1': [200, [{ third_party_id: null, supplier_id: 's1', code: 'S1', name: 'SCI du Fleuve', account_number: '' }]],
} satisfies Parameters<typeof pointOfSale>[2]
const expense = {
  id: 'f1', supplier_number: 'L-3', third_party_id: 't1', third_party: 'SCI du Fleuve', label: 'Loyer', invoiced_on: '2026-03-01', due_on: '2026-03-05', currency: 'USD', total: '1160.00', paid_amount: '0.00',
  status: 'a_approuver', overdue: true, mine: true, version: 2, has_file: true, entry_id: 'w1', cancel_entry_id: null, created_by: 'Paul', decided_by: '', decided_at: null, reason: '',
  lines: [{ account_id: 'a5', account_number: '6222', account_label: 'Loyers', department_id: 'd1', department: 'Administration', label: '', net: '1000.00', tax: 'TVA', tax_amount: '160.00', recoverable: true }],
}

test('une facture de frais ne s’enregistre que si ses lignes font le total', async () => {
  pointOfSale('/factures-frais/nouvelle', ['expense_invoice.view', 'expense_invoice.create'], {
    ...billing, 'POST /api/v1/accounting/expense-invoices @e1': [201, expense], 'GET /api/v1/accounting/expense-invoices/f1 @e1': [200, expense],
  })
  await screen.findByLabelText('Fournisseur')
  // Tapé d'un trait, avant que la liste n'arrive.
  fill('Fournisseur', 'S1 SCI du Fleuve')
  fill('Numéro de la facture', 'L-3')
  fill('Objet', 'Loyer')
  fill('Total du document, taxes comprises', '1 160')
  fill('Compte de charge ou d’immobilisation', '571')
  expect(screen.getByText('Ce compte ne reçoit pas de frais.')).toBeTruthy()
  fill('Compte de charge ou d’immobilisation', '6222')
  fill('Service', 'd1')
  fill('Montant hors taxe', '1000')
  const save = screen.getByRole('button', { name: 'Enregistrer' }) as HTMLButtonElement
  expect(save.disabled).toBe(true)
  fill('Taxe', 'TVA')
  fill('Montant de la taxe', '160')
  fireEvent.click(screen.getByLabelText('Récupérable'))
  await waitFor(() => expect(save.disabled).toBe(false))
  fireEvent.click(save)
  await waitFor(() => expect(sentTo('/expense-invoices')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/expense-invoices')[0][1]?.body))).toMatchObject({
    supplier_id: 's1', third_party_id: null, total: '1160', lines: [{ account_id: 'a5', department_id: 'd1', net: '1000', tax: 'TVA', tax_amount: '160', recoverable: true }],
  })
})

test('celui qui a saisi une facture de frais ne l’approuve pas', async () => {
  const open = (row: object) => pointOfSale('/factures-frais/f1', ['expense_invoice.view', 'expense_invoice.approve'], {
    ...billing, 'GET /api/v1/accounting/expense-invoices/f1 @e1': [200, row], 'POST /api/v1/accounting/expense-invoices/f1/refuse @e1': [200, { ...expense, status: 'annulee', version: 3 }],
  })
  open(expense)
  expect(await screen.findByText('Une autre personne doit donner son accord.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Donner mon accord' })).toBeNull()
  cleanup()
  open({ ...expense, mine: false })
  expect(await screen.findByRole('button', { name: 'Donner mon accord' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Refuser' }))
  fill('Motif', 'Déjà payée')
  fireEvent.click(screen.getByRole('button', { name: 'Refuser la facture' }))
  await waitFor(() => expect(sentTo('/refuse')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/refuse')[0][1]?.body))).toEqual({ version: 2, reason: 'Déjà payée' })
})

const owed = { kind: 'facture', object_id: 'i1', code: 'F1', name: 'Bralima', number: 'F-1', currency: 'USD', amount: '400.00', due_on: '2026-03-20', overdue: false, problem: '', order: '', bank: 'absentes' }
const paying = {
  ...writing,
  'GET /api/v1/accounting/payables @e1': [200, {
    active: true, today: '2026-03-10', journals: [{ id: 'j2', code: 'CA', label: 'Caisse', account_number: '571', currency: '', methods: ['especes'] }],
    payables: [
      { ...owed, kind: 'avoir', object_id: 'i0', number: 'F-0', amount: '30.00', due_on: null }, owed,
      { ...owed, object_id: 'i2', number: 'F-2', problem: 'dans_un_ordre', order: 'OR-1' }, { ...owed, object_id: 'i3', number: 'F-3', currency: 'CDF' },
    ],
  }],
  'GET /api/v1/accounting/payment-orders?page=1 @e1': [200, { count: 0, next: null, previous: null, results: [] }],
} satisfies Parameters<typeof pointOfSale>[2]
const order = {
  id: 'o1', number: 'OR-2', method: 'virement', journal_id: 'j2', journal: 'Banque', currency: 'USD', total: '370.00', suppliers: ['Bralima'], planned_on: '2026-03-10', paid_on: null, status: 'execute', version: 4,
  note: '', prepared_by: 'Paul', executed_by: 'Paul', executed_at: '2026-03-10T10:00:00Z', confirmed_by: '', file_hash: '', file_taken_at: null, reference: '', reason: '', entry_id: null, cancel_entry_id: null,
  lines: [
    { id: 'l1', kind: 'facture', third_party_id: 't1', third_party: 'Bralima', object_id: 'i1', number: 'F-1', amount: '400.00', withheld: '0.00', rejected: false, bank: 'validees' },
    { id: 'l2', kind: 'avoir', third_party_id: 't1', third_party: 'Bralima', object_id: 'i0', number: 'F-0', amount: '30.00', withheld: '0.00', rejected: false, bank: 'validees' },
  ],
}

test('un règlement se prépare depuis les factures à payer, avoir déduit', async () => {
  pointOfSale('/reglements', ['payment_order.view', 'payment_order.create'], {
    ...paying, 'POST /api/v1/accounting/payment-orders @e1': [201, order], 'GET /api/v1/accounting/payment-orders/o1 @e1': [200, order],
  })
  expect(((await screen.findByLabelText('Régler Bralima F-2')) as HTMLInputElement).disabled).toBe(true)
  expect(screen.getByText('Déjà dans OR-1')).toBeTruthy()
  fireEvent.click(screen.getByLabelText('Régler Bralima F-1'))
  // Une seule devise par ordre.
  expect((screen.getByLabelText('Régler Bralima F-3') as HTMLInputElement).disabled).toBe(true)
  fireEvent.click(screen.getByLabelText('Régler Bralima F-0'))
  fireEvent.click(screen.getByRole('button', { name: 'Régler 2 pièces' }))
  fill('Payer depuis', 'j2')
  expect((screen.getByLabelText('Moyen') as HTMLSelectElement).value).toBe('especes')
  fill('Retenue à la source', '20')
  expect(screen.getByText(/350,00/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer l’ordre' }))
  await waitFor(() => expect(sentTo('/payment-orders')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/payment-orders')[0][1]?.body))).toEqual({
    journal_id: 'j2', method: 'especes', currency: 'USD', planned_on: '2026-03-10', note: '',
    lines: [{ kind: 'avoir', amount: '30', object_id: 'i0' }, { kind: 'facture', amount: '400', object_id: 'i1', withheld: '20' }],
  })
})

test('un ordre exécuté se confirme avec la date et la référence de la banque', async () => {
  pointOfSale('/reglements/o1', ['payment_order.view', 'payment_order.execute'], {
    ...paying, 'GET /api/v1/accounting/payment-orders/o1 @e1': [200, order], 'POST /api/v1/accounting/payment-orders/o1/confirm @e1': [200, { ...order, status: 'confirme', version: 5 }],
  })
  expect(await screen.findByRole('button', { name: 'Télécharger le fichier' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer le paiement' }))
  fill('Date du paiement', '2026-03-10')
  fill('Référence de la banque ou du reçu', 'VIR-1')
  fireEvent.click(screen.getByLabelText('Bralima F-1'))
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer le paiement' }))
  await waitFor(() => expect(sentTo('/confirm')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/confirm')[0][1]?.body))).toEqual({ version: 4, paid_on: '2026-03-10', reference: 'VIR-1', rejected: ['l1'] })
})

test('chaque famille d’articles reçoit sa nature', async () => {
  const families = [{ name: 'Vins', nature: '', items: 3 }, { name: 'Riz', nature: 'matieres', items: 1 }]
  pointOfSale('/regles-imputation', ['posting_rule.view', 'posting_rule.publish'], {
    ...ruling, 'GET /api/v1/accounting/stock-families @e1': [200, families], 'PUT /api/v1/accounting/stock-families @e1': [200, families],
  })
  expect(await screen.findByText('1 famille sans nature : ses pièces restent en anomalie')).toBeTruthy()
  fill('Vins (3 articles)', 'marchandises')
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer 1 nature' }))
  const puts = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'PUT')
  await waitFor(() => expect(puts()).toHaveLength(1))
  expect(JSON.parse(String(puts()[0][1]?.body))).toEqual({ families: [{ name: 'Vins', nature: 'marchandises' }] })
})

const hotelResult = {
  company: 'Hôtels SARL', places: [{ id: 'e1', name: 'Hôtel' }, { id: 'e2', name: 'Annexe' }], whole: false, currency: 'USD', start: '2026-03-01', end: '2026-03-10', drafts: 1,
  services: [
    { id: 'd1', code: 'HEB', label: 'Hébergement', section: 'exploite', result: '700.00', previous: null, budget: null, lines: [
      { code: 'produits', amount: '1000.00', previous: null, budget: null, accounts: [{ account_id: 'a1', number: '706', label: 'Chambres', amount: '1000.00' }] },
      { code: 'personnel', amount: '-300.00', previous: null, budget: null, accounts: [] },
    ] },
    { id: 'd2', code: 'SPA', label: 'Spa', section: '', result: '20.00', previous: null, budget: null, lines: [] },
  ],
  below: [{ code: 'dotations', amount: '-50.00', previous: null, budget: null, accounts: [] }],
  totals: Object.fromEntries(['income', 'operated', 'shared', 'gross', 'after', 'below', 'unsorted', 'net'].map((k) => [k, { amount: k === 'net' ? '670.00' : '700.00', previous: null, budget: null }])),
  bridge: { books: '520.00', moves: [{ entry_id: 'n1', label: 'Siège', kind: 'repartition', day: '2026-03-10', amount: '150.00' }], net: '670.00' },
  hotels: [{ establishment: 'Hôtel', currency: 'USD', days: 8, missing_days: 1, available: 80, occupied: 40, occupancy: '0.500', adr: '25.00', revpar: '12.50' }],
  indicators: { income_per_available: '12.50', gross_per_available: null, cost_per_occupied: null, staff_share: '0.3125', food_cost: null, drink_cost: null },
}

test('le résultat de l’hôtel se lit par service, sans droit sur le dossier comptable', async () => {
  pointOfSale('/resultat-hotel', ['management_report.view'], { 'GET /api/v1/accounting/reports/hotel?establishment=e1 @e1': [200, hotelResult] })
  expect(await screen.findByText('31,3 %')).toBeTruthy()
  expect(screen.queryByText('Coût matière restauration')).toBeNull() // Donnée absente : rien d'inventé.
  expect(screen.getByText('1 journée à clôturer')).toBeTruthy()
  expect(screen.getByText(/40 chambres occupées sur 80 disponibles \(50 %\)/)).toBeTruthy()
  expect(screen.getByText('Services à classer')).toBeTruthy()
  expect(screen.queryByRole('option', { name: 'Toute la société' })).toBeNull()
  fireEvent.click(screen.getAllByRole('button', { name: 'Produits' })[0])
  expect(screen.getByText(/Chambres$/)).toBeTruthy()
  expect(screen.queryByRole('link', { name: '706' })).toBeNull()
  expect(screen.getByText(/Siège/)).toBeTruthy()
})

const splitKey = { id: 'k1', label: 'Moitié', basis: 'pourcentage', status: 'actif', version: 1, shares: [{ establishment_id: 'e1', establishment: 'Hôtel', department_id: null, department: '', value: '100.0000' }] }
const splitRow = { id: 'r1', label: 'Siège', establishment_id: 'e1', establishment: 'Hôtel', department_id: 'd1', department: 'Administration', accounts: [], key_id: 'k1', key: 'Moitié', status: 'actif', version: 1 }
const splitMonth = { currency: 'USD', period_id: 'p2', name: '02/2026', open: true, rows: [{ id: 'r1', label: 'Siège', entry_id: null, planned: '40.00', written: '0.00', problem: '', state: 'a_faire' }] }
const analyticReplies = {
  ...writing,
  'GET /api/v1/accounting/allocation-keys @e1': [200, [splitKey]], 'GET /api/v1/accounting/allocations @e1': [200, [splitRow]],
  'GET /api/v1/accounting/fiscal-years @e1': [200, [{ id: 'y1', periods: [{ id: 'p2', kind: 'mois', status: 'ouverte', starts_on: '2026-02-01', ends_on: '2026-02-28' }, { id: 'p3', kind: 'mois', status: 'ouverte', starts_on: '2026-03-01', ends_on: '2026-03-31' }] }]],
  'GET /api/v1/accounting/periods/p2/allocations @e1': [200, splitMonth],
  'GET /api/v1/accounting/analytic-entries?page=1 @e1': [200, { count: 0, next: null, previous: null, results: [] }],
} satisfies Record<string, Reply>

test('les répartitions du mois écoulé se passent d’un clic', async () => {
  const replies = pointOfSale('/analytique', ['analytic_entry.manage'], { ...analyticReplies, 'POST /api/v1/accounting/periods/p2/allocations @e1': [200, {}] })
  const button = await screen.findByRole('button', { name: 'Passer les répartitions de 02/2026' })
  expect(screen.getByText('À passer')).toBeTruthy()
  replies['GET /api/v1/accounting/periods/p2/allocations @e1'] = [200, { ...splitMonth, rows: [{ ...splitMonth.rows[0], written: '40.00', state: 'a_jour' }] }]
  fireEvent.click(button)
  expect(await screen.findByText('À jour')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Passer les répartitions/ })).toBeNull()
})

test('une clé calculée ne demande aucune valeur', async () => {
  pointOfSale('/analytique', ['analytic_entry.manage'], { ...analyticReplies, 'POST /api/v1/accounting/allocation-keys @e1': [201, []] })
  fireEvent.click(await screen.findByRole('button', { name: 'Ajouter une clé' }))
  fill('Nom de la clé', 'Chambres')
  expect(screen.getByLabelText('Pourcentage')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Base'), { target: { value: 'chambres_occupees' } })
  expect(screen.queryByLabelText('Pourcentage')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(sentTo('/allocation-keys').some(([, init]) => init?.method === 'POST')).toBe(true))
  const [, init] = sentTo('/allocation-keys').find(([, i]) => i?.method === 'POST')!
  expect(JSON.parse(String(init?.body))).toEqual({ label: 'Chambres', basis: 'chambres_occupees', shares: [{ establishment_id: 'e1', department_id: null, value: null }] })
})

test('une charge validée change de service avec un motif', async () => {
  const line = { ...bookEntry.lines[0], id: 'l1' }
  pointOfSale('/ecritures/w1', ['journal_entry.view', 'analytic_entry.manage'], {
    ...writing, 'GET /api/v1/accounting/entries/w1 @e1': [200, { ...bookEntry, status: 'validee', lines: [line, { ...bookEntry.lines[1], id: 'l2' }] }],
    'POST /api/v1/accounting/analytic-entries @e1': [201, {}],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Changer le service du compte 6054' }))
  await screen.findByRole('option', { name: 'Administration' })
  fireEvent.change(screen.getByLabelText('Nouveau service'), { target: { value: 'd1' } })
  fill('Montant (vide : tout ce qui reste)', '30,50')
  fill('Motif', 'Lingerie')
  fireEvent.click(screen.getByRole('button', { name: 'Changer de service' }))
  expect(await screen.findByText(/Le service est changé/)).toBeTruthy()
  expect(JSON.parse(String(sentTo('/analytic-entries')[0][1]?.body))).toEqual({ line_id: 'l1', establishment_id: 'e1', department_id: 'd1', reason: 'Lingerie', amount: '30.5' })
})

const exportTemplate = { name: '18 colonnes', columns: [{ title: 'JournalCode', field: 'journal_code' }, { title: 'Debit', field: 'debit' }], delimiter: 'tabulation', decimal_comma: true, date_format: 'AAAAMMJJ', with_titles: true }
const exportReplies = {
  ...writing,
  'GET /api/v1/accounting/export-templates @e1': [200, { fields_known: ['journal_code', 'debit'], starter: exportTemplate, rows: [] }],
  'GET /api/v1/accounting/exports/files?page=1 @e1': [200, { count: 1, next: null, previous: null, results: [{ id: 'x1', kind: 'journal', format: 'csv', template: '', starts_on: '2026-01-01', ends_on: '2026-02-28', establishment: '', sha256: 'abc', size: 1200, note: '', created_at: '2026-03-01T08:00:00Z', created_by: 'Ada', later: 2 }] }],
} satisfies Record<string, Reply>

test('les exports disent ce qui a changé depuis, et demandent un modèle pour un autre logiciel', async () => {
  pointOfSale('/exports-comptables', ['accounting_report.export'], { ...exportReplies, 'POST /api/v1/accounting/export-templates @e1': [201, {}] })
  expect(await screen.findByText('2 écritures ajoutées depuis')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Contenu'), { target: { value: 'ecritures' } })
  expect((screen.getByRole('button', { name: 'Télécharger' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter un modèle' }))
  fireEvent.click(screen.getByRole('button', { name: 'Descendre la colonne 1' }))
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(sentTo('/export-templates').some(([, init]) => init?.method === 'POST')).toBe(true))
  const [, init] = sentTo('/export-templates').find(([, i]) => i?.method === 'POST')!
  expect(JSON.parse(String(init?.body)).columns.map((c: { field: string }) => c.field)).toEqual(['debit', 'journal_code'])
})

// Inventaire et clôture annuelle (lot C-L9).

const inventoryWork = { code: 'charges_avance', label: 'Charges constatées d’avance', form: 'periode', reverses: true, state: '', reason: '', by: '', at: null, entries: [] }
const yearClosing = {
  id: 'y1', starts_on: '2026-01-01', ends_on: '2026-12-31', closed: false, due_on: '2027-04-30', days_left: 40, currency: 'USD', result: '200.00',
  steps: [{ code: 'mois', done: true, open: true }, { code: 'travaux', done: true, open: true }, { code: 'controles', done: true, open: true }, { code: 'revision', done: true, open: true }, { code: 'cloture', done: false, open: true }],
  checks: [{ step: 'controles', code: 'ATTENTE_NON_SOLDEE', blocking: false, detail: '4711 : 25.00' }],
  works: [inventoryWork], reviewed_at: '2027-03-01T10:00:00Z', reviewed_by: 'Ada', review_note: '', missing_notes: [],
  result_accounts: [{ id: 'a131', number: '131', label: 'Bénéfice' }], pending: null, done: null, appropriation: null,
}
const closingReplies = (body: unknown) => ({
  ...writing,
  'GET /api/v1/accounting/fiscal-years @e1': [200, [bookYear]],
  'GET /api/v1/accounting/fiscal-years/y1/closing @e1': [200, body],
}) as Record<string, Reply>

test('clôturer l’exercice demande un motif, puis une seconde personne', async () => {
  const pending = { requested_at: '2027-03-02T10:00:00Z', requested_by: 'Ada', requested_by_me: false, justifications: { ATTENTE_NON_SOLDEE: 'Vu' }, version: 1 }
  const replies = pointOfSale('/cloture-annuelle', ['accounting_report.view', 'fiscal_year.close'], {
    ...closingReplies(yearClosing),
    'POST /api/v1/accounting/fiscal-years/y1/closing @e1': [201, { ...yearClosing, pending }],
    'POST /api/v1/accounting/fiscal-years/y1/closing/confirm @e1': [200, { ...yearClosing, pending: null, closed: true }],
  })
  fireEvent.change(await screen.findByLabelText(/^Motif : Comptes d’attente non soldés/), { target: { value: 'Vu' } })
  replies['GET /api/v1/accounting/fiscal-years/y1/closing @e1'] = [200, { ...yearClosing, pending }]
  fireEvent.click(screen.getByRole('button', { name: 'Demander la clôture' }))
  const confirm = await screen.findByRole('button', { name: 'Clôturer l’exercice 2026' }) as HTMLButtonElement
  expect(JSON.parse(String(sentTo('/y1/closing')[0][1]?.body))).toEqual({ result_account_id: 'a131', justifications: { ATTENTE_NON_SOLDEE: 'Vu' } })
  expect(confirm.disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('Tapez 2026 pour confirmer'), { target: { value: '2026' } })
  fireEvent.click(confirm)
  await waitFor(() => expect(sentTo('/closing/confirm').length).toBe(1))
  expect(JSON.parse(String(sentTo('/closing/confirm')[0][1]?.body))).toEqual({ version: 1 })
})

test('une charge d’avance se calcule au jour près', async () => {
  const prepaid = { ...bookAccount, id: 'a476', number: '476', label: 'Charges d’avance' }
  pointOfSale('/cloture-annuelle?view=travaux', ['accounting_report.view', 'account.view', 'journal_entry.create'], {
    ...closingReplies(yearClosing),
    'GET /api/v1/accounting/accounts @e1': [200, [prepaid, bookAccount]],
    'GET /api/v1/accounting/fiscal-years/y1/works/charges_avance @e1': [200, { code: 'charges_avance', label: 'Charges', form: 'periode', reverses: true, debit: { id: 'a476', number: '476', label: 'Charges d’avance' }, credit: null, loss: null, gain: null, bases: [], gaps: [], missing: [] }],
    'POST /api/v1/accounting/fiscal-years/y1/works/charges_avance @e1': [201, yearClosing],
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Préparer l’écriture/ }))
  const submit = await screen.findByRole('button', { name: 'Créer le brouillard' }) as HTMLButtonElement
  fireEvent.change(screen.getByLabelText('Compte crédité'), { target: { value: '6054' } })
  const service = screen.getByLabelText('Service') as HTMLSelectElement
  fireEvent.change(service, { target: { value: service.options[1].value } })
  fireEvent.change(screen.getByLabelText('Montant de base'), { target: { value: '1 200' } })
  expect(submit.disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('Du'), { target: { value: '2026-10-01' } })
  fireEvent.change(screen.getByLabelText('Au'), { target: { value: '2027-09-30' } })
  expect(screen.getByRole('status').textContent).toMatch(/897,53/)
  fireEvent.click(submit)
  await waitFor(() => expect(sentTo('/works/charges_avance').some(([, init]) => init?.method === 'POST')).toBe(true))
  const sent = JSON.parse(String(sentTo('/works/charges_avance').find(([, init]) => init?.method === 'POST')![1]?.body))
  expect(sent.reverses).toBe(true)
  expect(sent.rows[0]).toMatchObject({ debit_account_id: 'a476', credit_account_id: 'a1', base: '1200', starts_on: '2026-10-01', ends_on: '2027-09-30' })
})

test('le résultat s’affecte en entier', async () => {
  const reserve = { ...bookAccount, id: 'a118', number: '118', label: 'Réserves' }
  pointOfSale('/cloture-annuelle?view=a_nouveaux', ['accounting_report.view', 'account.view', 'journal_entry.create'], {
    ...closingReplies({ ...yearClosing, closed: true, appropriation: { amount: '200.00', entry_id: null, reference: '', status: '' } }),
    'GET /api/v1/accounting/accounts @e1': [200, [reserve]],
    'GET /api/v1/accounting/fiscal-years/y1/opening @e1': [200, { definitive: true, currency: 'USD', debit: '200.00', credit: '200.00', rows: [{ account_id: 'a5', number: '521', label: 'Banque', parties: 0, lines: 1, debit: '200.00', credit: '0.00' }, { account_id: 'a131', number: '131', label: 'Bénéfice', parties: 0, lines: 1, debit: '0.00', credit: '200.00' }] }],
    'POST /api/v1/accounting/fiscal-years/y1/appropriation @e1': [201, yearClosing],
  })
  const amount = await screen.findByLabelText('Montant')
  const submit = screen.getByRole('button', { name: 'Créer le brouillard' }) as HTMLButtonElement
  fireEvent.change(screen.getByLabelText(/^Compte : réserves/), { target: { value: '118' } })
  await waitFor(() => expect(submit.disabled).toBe(false))
  fireEvent.change(amount, { target: { value: '150' } })
  expect(submit.disabled).toBe(true)
  fireEvent.change(amount, { target: { value: '200' } })
  fireEvent.click(submit)
  await waitFor(() => expect(sentTo('/appropriation').length).toBe(1))
  expect(JSON.parse(String(sentTo('/appropriation')[0][1]?.body)).lines).toEqual([{ account_id: 'a118', third_party_id: null, amount: '200' }])
})

test('une note annexe se rédige, un flux montre ses comptes', async () => {
  const annexes = {
    definitive: false, currency: 'USD', kept_from: '2026-01-01', starts_on: '2026-01-01', ends_on: '2026-12-31', problems: [],
    flows: [{ code: 'FA', label: 'Capacité d’autofinancement', kind: 'poste', amount: '200.00', previous: null, accounts: [{ account_id: 'a7', number: '706', label: 'Services', amount: '200.00' }] }],
    notes: [{ number: 2, code: 'faits', label: 'Faits marquants', kind: 'texte', text: '', head: [], rows: [], total: [] }],
  }
  pointOfSale('/etats-financiers?view=flux', ['accounting_report.view', 'journal_entry.create'], {
    ...writing,
    'GET /api/v1/accounting/fiscal-years @e1': [200, [bookYear]],
    'GET /api/v1/accounting/fiscal-years/y1/annexes @e1': [200, annexes],
    'PUT /api/v1/accounting/fiscal-years/y1/notes/faits @e1': [200, annexes],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'FA Capacité d’autofinancement' }))
  expect(screen.getByRole('link', { name: '706' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Notes annexes' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Rédiger la note : Note 2 : Faits marquants' }))
  fireEvent.change(screen.getByLabelText('Texte de la note'), { target: { value: 'Ouverture' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  const put = () => vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url).endsWith('/notes/faits') && init?.method === 'PUT')
  await waitFor(() => expect(put().length).toBe(1))
  expect(JSON.parse(String(put()[0][1]?.body))).toEqual({ text: 'Ouverture' })
})

// Immobilisations, budgets, prévision et consolidation (lot C-L10).
const assetFamily = {
  id: 'fa1', label: 'Cuisine', method: 'lineaire', months: 60, asset_account_id: 'c1', asset_account: '2411', depreciation_account_id: 'c2', depreciation_account: '2841',
  charge_account_id: 'c3', charge_account: '6813', status: 'actif', version: 1,
}
const spending = { line_id: 'l1', entry_id: 'n1', entry: 'OD-2026-000004', day: '2026-03-02', account_id: 'c1', account: '2411', establishment_id: 'e1', establishment: 'Hôtel', label: 'Four', amount: '12000.00' }
const oven = {
  id: 'im1', code: 'IMM-1', label: 'Four', family_id: 'fa1', family: 'Cuisine', establishment_id: 'e1', establishment: 'Hôtel', department_id: 'd1', department: 'Administration', location: '', status: 'en_service',
  acquired_on: '2026-03-02', in_service_on: '2026-03-02', cost: '12000.00', net: '11800.00', version: 3, account_id: 'c1', account: '2411', serial_number: '', note: '', has_photo: false, started: true,
  service_entry_id: null, exit_kind: '', exit_on: null, exit_price: null, exit_reason: '', exit_entry_id: null, exit_draft: false, costs: [{ id: 'k1', kind: 'achat', label: '', amount: '12000.00', line_id: 'l1', entry_id: 'n1', entry: 'OD-2026-000004' }],
  components: [{
    id: 'cp1', label: 'Four', cost: '12000.00', residual: '0.00', method: 'lineaire', months: 60, opening: '0.00', depreciated: '200.00', plan_from: '2026-03-01', depreciation_account_id: 'c2', depreciation_account: '2841',
    charge_account_id: 'c3', charge_account: '6813', schedule: [{ year: 2026, amount: '2000.00', booked: '200.00', total: '2000.00', net: '10000.00' }],
  }],
}
const assetReplies = {
  ...writing,
  'GET /api/v1/accounting/fixed-asset-families @e1': [200, [assetFamily]],
  'GET /api/v1/accounting/fixed-assets/setup @e1': [200, { today: '2026-03-10', currency: 'USD', kept_from: '2026-01-01', places: [{ id: 'e1', number: 'HTL', label: 'Hôtel' }], departments: [{ id: 'd1', number: 'ADM', label: 'Administration' }] }],
  'GET /api/v1/accounting/fixed-assets/control @e1': [200, { currency: 'USD', today: '2026-03-10', kept_from: '2026-01-01', candidates: [spending], gaps: [{ number: '2411', books: '12000.00', cards: '0.00', gap: '12000.00' }] }],
} satisfies Record<string, Reply>

test('une dépense validée devient une fiche avec le plan de sa famille', async () => {
  pointOfSale('/immobilisations?view=depenses', ['fixed_asset.view', 'fixed_asset.edit'], {
    ...assetReplies, 'POST /api/v1/accounting/fixed-assets @e1': [201, oven], 'GET /api/v1/accounting/fixed-assets/im1 @e1': [200, oven],
  })
  expect(await screen.findByText(/l’exercice ne se clôture pas/)).toBeTruthy()
  fireEvent.click(screen.getByRole('link', { name: 'Créer la fiche de Four' }))
  fireEvent.change(await screen.findByLabelText('Service'), { target: { value: 'd1' } })
  expect(screen.getByText('Coût d’entrée : 12 000,00 USD', { normalizer: (s) => s.replace(/\s/g, ' ') })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(sentTo('/fixed-assets').length).toBe(1))
  const sent = JSON.parse(String(sentTo('/fixed-assets')[0][1]?.body))
  expect(sent).toMatchObject({
    label: 'Four', family_id: 'fa1', account_id: 'c1', in_service_on: '2026-03-02', costs: [{ kind: 'achat', amount: '12000', line_id: 'l1' }],
    components: [{ cost: '12000', months: 60, depreciation_account_id: 'c2', charge_account_id: 'c3', opening: null }],
  })
  // La fiche ouverte : dotée, elle ne propose plus de corriger sa valeur.
  expect(await screen.findByText('Tableau d’amortissement')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Modifier' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Sortir le bien' })).toBeNull()
})

test('l’étiquette scannée ouvre l’inventaire en cours sur ce bien', async () => {
  const count = { id: 'ic1', establishment_id: 'e1', establishment: 'Hôtel', started_on: '2026-03-10', closed_at: null, closed_by: '', seen: 0 }
  const unseen = { asset_id: 'im1', code: 'IMM-1', label: 'Four', location: 'Cuisine', state: '', note: '' }
  pointOfSale('/immobilisations/inventaire?code=IMM-1', ['fixed_asset.view', 'fixed_asset.edit'], {
    'GET /api/v1/accounting/asset-counts @e1': [200, [count]],
    'GET /api/v1/accounting/fixed-assets?search=IMM-1&page=1 @e1': [200, { count: 1, next: null, previous: null, results: [oven] }],
    'GET /api/v1/accounting/asset-counts/ic1 @e1': [200, { ...count, assets: [unseen] }],
    'POST /api/v1/accounting/asset-counts/ic1/sightings @e1': [200, { ...count, seen: 1, assets: [{ ...unseen, state: 'abime' }] }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Vu, abîmé' }))
  expect(await screen.findByText('IMM-1 noté')).toBeTruthy()
  expect(JSON.parse(String(sentTo('/sightings')[0][1]?.body))).toEqual({ code: 'IMM-1', state: 'abime', location: 'Cuisine', note: '' })
})

const twelve = (value: string) => Array.from({ length: 12 }, () => value)
const plan = {
  id: 'b1', year_id: 'y1', establishment_id: 'e1', establishment: 'Hôtel', number: 1, status: 'brouillon', note: '', approved_at: null, approved_by: '', mine: true, version: 2, currency: 'USD',
  months: Array.from({ length: 12 }, (_, i) => `2026-${String(i + 1).padStart(2, '0')}-01`), rows: [{ department_id: 'd1', department: 'Administration', prefix: '60', amounts: twelve('100.00') }],
}
const budgetList = {
  today: '2026-03-10', currency: 'USD', years: [{ id: 'y1', starts_on: '2026-01-01', ends_on: '2026-12-31' }], places: [{ id: 'e1', name: 'Hôtel' }], departments: [{ id: 'd1', name: 'Administration' }], budgets: [plan],
}

test('une ligne de budget se répète sur l’année, et l’auteur n’approuve pas', async () => {
  pointOfSale('/budgets/b1', ['budget.view', 'budget.edit', 'budget.approve'], {
    'GET /api/v1/accounting/budgets/b1 @e1': [200, plan], 'GET /api/v1/accounting/budgets @e1': [200, budgetList], 'PUT /api/v1/accounting/budgets/b1 @e1': [200, plan],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Ajouter une ligne' }))
  fill('Compte ou groupe', '66', 1)
  fill('01/2026', '1 250,5', 1)
  fireEvent.click(screen.getAllByRole('button', { name: 'Répéter le premier mois' })[1])
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  const put = () => vi.mocked(fetch).mock.calls.find(([, o]) => o?.method === 'PUT')
  await waitFor(() => expect(put()).toBeTruthy())
  const sent = JSON.parse(String(put()![1]?.body))
  expect(sent.rows[1]).toEqual({ department_id: 'd1', prefix: '66', amounts: twelve('1250.5') })
  expect(screen.queryByRole('button', { name: 'Approuver' })).toBeNull()
  expect(screen.getByText(/une autre personne doit l’approuver/)).toBeTruthy()
})

test('le suivi signale ce qui sort du budget', async () => {
  const total = { code: 'charges', actual: '150.00', budget: '100.00', previous: '0.00', gap: '50.00', percent: '50.0' }
  pointOfSale('/budgets', ['budget.view'], {
    'GET /api/v1/accounting/budgets @e1': [200, budgetList],
    'GET /api/v1/accounting/reports/budget?establishment=e1&start=2026-03-01&end=2026-03-31 @e1': [200, {
      currency: 'USD', number: 1, has_previous: false, totals: [total],
      rows: [
        { department_id: 'd1', department: 'Administration', prefix: '60', label: 'Achats', gain: false, planned: true, actual: '130.00', budget: '100.00', previous: null, gap: '30.00', percent: '30.0', previous_percent: null, adverse: true },
        { department_id: 'd1', department: 'Administration', prefix: '622', label: 'Locations', gain: false, planned: false, actual: '20.00', budget: '0.00', previous: null, gap: '20.00', percent: null, previous_percent: null, adverse: true },
      ],
    }],
  })
  expect(await screen.findByText('Hors budget')).toBeTruthy()
  expect(screen.getByText('+30 %')).toBeTruthy()
  expect(screen.queryByText('Un an avant')).toBeNull()
})

test('la prévision dit la première semaine trop basse', async () => {
  const weeks = [{ start: '2026-03-09', end: '2026-03-15' }, { start: '2026-03-16', end: '2026-03-22' }]
  pointOfSale('/prevision-tresorerie', ['cash_forecast.view'], {
    ...writing, 'GET /api/v1/accounting/cash-schedules @e1': [200, []],
    'GET /api/v1/accounting/cash-forecast?weeks=13 @e1': [200, {
      today: '2026-03-10', weeks, delay: 0, accounts: [],
      tables: [{ currency: 'USD', opening: '100.00', late: '40.00', rows: [{ source: 'echeances', amounts: ['0.00', '-300.00'] }], closing: ['100.00', '-200.00'], possible: ['0.00', '0.00'], floor: '0.00', low: [1] }],
      details: [{ source: 'echeances', week: 1, day: '2026-03-20', currency: 'USD', amount: '-300.00', label: 'Banque' }],
    }],
  })
  expect((await screen.findByRole('alert')).textContent).toContain('semaine du 16/03/2026')
  expect(screen.getByText(/Clients en retard, non comptés/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Échéances répétées' }))
  expect(screen.getByText('20/03/2026 · Banque')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Ajouter une échéance' })).toBeNull()
})

test('un écart entre sociétés s’explique avant de s’éliminer', async () => {
  const shown = {
    id: 'g1', label: 'Groupe', starts_on: '2026-01-01', ends_on: '2026-03-31', currency: 'USD', version: 1, conversion: '0.00', assets: [], liabilities: [], income: [], hotel: [], eliminations: [], problems: [],
    members: [{ ledger_id: 'lg1', name: 'Alpha', currency: 'USD', closing: '1', average: '1', conversion: '0.00' }, { ledger_id: 'lg2', name: 'Bravo', currency: 'EUR', closing: '3.00000000', average: '2.01', conversion: '-4.00' }],
    proposals: [{ kind: 'creances_dettes', creditor_id: 'lg1', creditor: 'Alpha', debtor_id: 'lg2', debtor: 'Bravo', creditor_amount: '100.00', debtor_amount: '120.00', amount: '100.00', gap: '-20.00' }],
  }
  pointOfSale('/consolidation/g1', ['consolidation.view', 'consolidation.manage'], {
    'GET /api/v1/accounting/consolidations/g1 @e1': [200, shown], 'POST /api/v1/accounting/consolidations/g1/eliminations @e1': [204, null],
    'GET /api/v1/accounting/consolidations @e1': [200, { today: '2026-03-31', home: 'lg1', companies: [], consolidations: [], parties: [] }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Éliminations (1)' }))
  fill('D’où vient l’écart', 'Change')
  fireEvent.click(screen.getByRole('button', { name: 'Éliminer' }))
  await waitFor(() => expect(sentTo('/eliminations').length).toBe(1))
  expect(JSON.parse(String(sentTo('/eliminations')[0][1]?.body))).toEqual({ kind: 'creances_dettes', creditor_id: 'lg1', debtor_id: 'lg2', reason: 'Change' })
})

const broken = {
  id: 'r1', number: 'DI-1', location_id: 'l1', location: 'Étage 1 / 101', equipment: null, family: 'Climatisation', description: 'Fuite d’eau', priority: 'haute', is_blocking: true,
  status: 'nouvelle', due_at: '2026-03-10T10:00:00Z', late: true, created_at: '2026-03-10T06:00:00Z', requested_by: 'Aline', followers: 0, order: null, version: 1,
  mine: true, can_reopen: false, photos: [], rejection_reason: '', reopen_reason: '', solved_at: null, solution: '', previous_order: null,
}
const job = {
  id: 'o1', number: 'OT-1', kind: 'correctif', priority: 'urgente', title: 'Réparer la fuite', location_id: 'l1', location: 'Étage 1 / 101', equipment: null, is_blocking: true,
  assignee_kind: 'technicien', assignee_id: 'u1', team_id: null, provider_id: null, assignee: 'Jean', planned_on: '2026-03-10', resume_on: null, status: 'planifie', late: false, version: 3,
  description: '', safety: 'Couper l’eau', warranty_until: null, warranty_contact: '', warranty_reason: '', created_at: '2026-03-10T06:00:00Z', started_at: null, finished_at: null, finished_by: '',
  wait_reason: '', wait_note: '', cause: '', solution: '', return_reason: '', must_check: true, checked_at: null, checked_by: '', closed_at: null, closed_by: '', cancel_reason: '',
  mine: true, working: false, minutes: 0, tasks: [{ id: 't1', label: 'Remettre l’eau', state: 'a_faire' }], times: [], photos: [], requests: [], previous: null, following: [],
}
const reporting = {
  'GET /api/v1/maintenance/requests/options @e1': [200, {
    locations: [{ id: 'l1', path: 'Étage 1 / 101' }, { id: 'l2', path: 'Cuisine' }], families: [{ id: 'f1', name: 'Climatisation' }],
    equipment: [{ id: 'q1', name: 'Climatiseur', code: 'EQ-1', location_id: 'l1', family_id: 'f1' }],
  }] as Reply,
}

test('signaler une panne propose d’abord la demande déjà ouverte', async () => {
  pointOfSale('/signaler-une-panne', ['maintenance_request.create'], {
    ...reporting,
    'GET /api/v1/maintenance/requests/similar?location=l1&family=f1 @e1': [200, [broken]],
    'POST /api/v1/maintenance/requests/r1/join @e1': [200, broken],
    'POST /api/v1/maintenance/requests @e1': [201, { ...broken, id: 'r2', number: 'DI-2' }],
  })
  fireEvent.change(await screen.findByLabelText('Lieu'), { target: { value: '101' } })
  fireEvent.blur(screen.getByLabelText('Lieu'))
  fill('Type de problème', 'f1')
  fireEvent.click(await screen.findByRole('button', { name: 'C’est le même problème' }))
  expect(await screen.findByText(/vous serez prévenu/)).toBeTruthy()
  fill('Que se passe-t-il ?', 'Bruit fort')
  fireEvent.click(screen.getByLabelText('Il y a un danger pour les personnes'))
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }))
  expect(await screen.findByText('Demande DI-2 envoyée.')).toBeTruthy()
  expect(JSON.parse(String(sentTo('/requests')[0][1]?.body))).toEqual({ location_id: 'l1', equipment_id: null, family_id: 'f1', description: 'Bruit fort', is_blocking: false, danger: true })
})

test('une photo refusée ne crée pas une seconde demande', async () => {
  const replies = pointOfSale('/signaler-une-panne?code=eq-1', ['maintenance_request.create'], {
    ...reporting,
    'GET /api/v1/maintenance/requests/similar?location=l1&family=f1 @e1': [200, []],
    'POST /api/v1/maintenance/requests @e1': [201, { ...broken, id: 'r2', number: 'DI-2' }],
    'POST /api/v1/maintenance/requests/r2/photos @e1': [400, { error: { code: 'PHOTO', message: 'Image illisible.', fields: {} } }],
  })
  expect(((await screen.findByLabelText('Lieu')) as HTMLInputElement).value).toBe('Étage 1 / 101')
  fill('Que se passe-t-il ?', 'Fuite')
  fireEvent.change(screen.getByLabelText('Photo (facultative)'), { target: { files: [new File(['x'], 'p.png', { type: 'image/png' })] } })
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }))
  const again = await screen.findByRole('button', { name: 'Renvoyer la photo' })
  replies['POST /api/v1/maintenance/requests/r2/photos @e1'] = [200, { ...broken, id: 'r2', number: 'DI-2' }]
  fireEvent.click(again)
  expect(await screen.findByText('Demande DI-2 envoyée.')).toBeTruthy()
  expect(sentTo('/maintenance/requests').length).toBe(1)
})

test('le responsable technique trie une demande', async () => {
  const replies = pointOfSale('/demandes-intervention/r1', ['maintenance_request.view', 'work_order.view', 'work_order.create', 'work_order.plan'], {
    'GET /api/v1/maintenance/requests/r1 @e1': [200, broken],
    'POST /api/v1/maintenance/requests/r1/assign @e1': [200, broken],
  })
  const make = await screen.findByRole('button', { name: 'Créer un ordre de travail' })
  expect(screen.getByText('En retard')).toBeTruthy()
  replies['GET /api/v1/maintenance/requests/r1 @e1'] = [200, { ...broken, status: 'prise_en_charge', late: false, version: 2, order: { id: 'o1', number: 'OT-1', status: 'a_planifier' } }]
  fireEvent.click(make)
  expect((await screen.findByRole('link', { name: 'OT-1' })).getAttribute('href')).toBe('/ordres-de-travail/o1')
  expect(screen.queryByText('Traiter la demande')).toBeNull()
  expect(JSON.parse(String(sentTo('/assign')[0][1]?.body))).toEqual({ version: 1 })
})

test('au téléphone, le technicien travaille sans réseau puis tout part', async () => {
  localStorage.clear()
  const mine = { ...job, times: [], started_at: null }
  const replies = pointOfSale('/mes-ordres', ['work_order.view', 'work_order.execute'], {
    'GET /api/v1/maintenance/my-work-orders @e1': [200, { today: '2026-03-10', orders: [mine] }],
  })
  fireEvent.click(await screen.findByRole('link', { name: /Réparer la fuite/ }))
  const start = await screen.findByRole('button', { name: 'Commencer' })
  expect((screen.getByLabelText('Remettre l’eau') as HTMLInputElement).disabled).toBe(true)
  const online = vi.mocked(fetch).getMockImplementation()!
  vi.mocked(fetch).mockImplementation(async () => { throw new TypeError('Failed to fetch') })
  fireEvent.click(start)
  fireEvent.click(await screen.findByRole('button', { name: 'Terminer' }))
  expect(await screen.findByText('Hors ligne')).toBeTruthy()
  expect((screen.getByRole('button', { name: 'Terminer le travail' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByLabelText('Remettre l’eau'))
  if (!screen.queryByRole('button', { name: 'Terminer le travail' })) fireEvent.click(screen.getByRole('button', { name: 'Terminer' }))
  fill('Ce qui a été fait (obligatoire : le lieu était indisponible)', 'Joint changé')
  fireEvent.click(screen.getByRole('button', { name: 'Terminer le travail' }))
  expect(await screen.findByText('3 gestes gardés sur ce téléphone, pas encore envoyés.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Terminer' })).toBeNull()

  const done = { ...mine, status: 'termine', solution: 'Joint changé', tasks: [{ ...job.tasks[0], state: 'faite' }] }
  replies['POST /api/v1/maintenance/work-orders/o1/gestures @e1'] = [200, done]
  replies['GET /api/v1/maintenance/my-work-orders @e1'] = [200, { today: '2026-03-10', orders: [done] }]
  vi.mocked(fetch).mockClear()
  vi.mocked(fetch).mockImplementation(online)
  window.dispatchEvent(new Event('online'))
  await waitFor(() => expect(screen.queryByText('Hors ligne')).toBeNull())
  const kinds = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith('/gestures')).map(([, init]) => JSON.parse(String(init?.body)).kind)
  expect(kinds).toEqual(['commencer', 'point', 'terminer'])
})

test('un geste refusé reste lisible et demande une décision', async () => {
  localStorage.clear()
  pointOfSale('/mes-ordres/o1', ['work_order.view', 'work_order.execute'], {
    'GET /api/v1/maintenance/my-work-orders @e1': [200, { today: '2026-03-10', orders: [job] }],
    'POST /api/v1/maintenance/work-orders/o1/gestures @e1': [409, { code: 'ORDRE_FERME', message: 'Cet ordre est clos.' }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Commencer' }))
  expect(await screen.findByText('Cet ordre est clos.')).toBeTruthy()
  expect(screen.getByText('1 ordre a un geste refusé : vous devez décider.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Terminer' })).toBeNull()
  vi.stubGlobal('confirm', () => true)
  fireEvent.click(screen.getByRole('button', { name: 'Y renoncer' }))
  expect(await screen.findByRole('button', { name: 'Commencer' })).toBeTruthy()
})

test('le technicien exécute l’ordre sans pouvoir le clôturer', async () => {
  const replies = pointOfSale('/ordres-de-travail/o1', ['work_order.view', 'work_order.execute'], {
    'GET /api/v1/maintenance/work-orders/o1 @e1': [200, job],
    'POST /api/v1/maintenance/work-orders/o1/start @e1': [200, job],
    'PUT /api/v1/maintenance/work-orders/o1/tasks/t1 @e1': [200, job],
    'POST /api/v1/maintenance/work-orders/o1/finish @e1': [200, job],
  })
  const start = await screen.findByRole('button', { name: 'Commencer' })
  expect(screen.getByText('Couper l’eau')).toBeTruthy()
  expect((screen.getByLabelText('Remettre l’eau') as HTMLInputElement).disabled).toBe(true)
  const running = { ...job, status: 'en_cours', working: true, started_at: '2026-03-10T08:00:00Z' }
  replies['GET /api/v1/maintenance/work-orders/o1 @e1'] = [200, running]
  fireEvent.click(start)
  fireEvent.click(await screen.findByRole('button', { name: 'Terminer' }))
  expect((screen.getByRole('button', { name: 'Terminer le travail' }) as HTMLButtonElement).disabled).toBe(true)
  replies['GET /api/v1/maintenance/work-orders/o1 @e1'] = [200, { ...running, tasks: [{ ...job.tasks[0], state: 'faite' }] }]
  fireEvent.click(screen.getByLabelText('Remettre l’eau'))
  // Cocher un point referme le panneau : on rouvre le compte rendu.
  await waitFor(() => expect((screen.getByLabelText('Remettre l’eau') as HTMLInputElement).checked).toBe(true))
  if (!screen.queryByRole('button', { name: 'Terminer le travail' })) fireEvent.click(screen.getByRole('button', { name: 'Terminer' }))
  fill('Ce qui a été fait (obligatoire : le lieu était indisponible)', 'Joint changé')
  replies['GET /api/v1/maintenance/work-orders/o1 @e1'] = [200, { ...running, status: 'termine', working: false, solution: 'Joint changé' }]
  fireEvent.click(screen.getByRole('button', { name: 'Terminer le travail' }))
  expect(await screen.findByText(/contrôlé par une autre personne/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Clôturer' })).toBeNull()
  expect(JSON.parse(String(sentTo('/finish')[0][1]?.body))).toEqual({ cause: '', solution: 'Joint changé' })
})

test('un ordre à contrôler ne se clôture qu’après le contrôle', async () => {
  const done = { ...job, status: 'termine', mine: false }
  const replies = pointOfSale('/ordres-de-travail/o1', ['work_order.view', 'work_order.check', 'work_order.close'], {
    'GET /api/v1/maintenance/work-orders/o1 @e1': [200, done],
    'POST /api/v1/maintenance/work-orders/o1/check @e1': [200, done],
  })
  const accept = await screen.findByRole('button', { name: 'Valider le travail' })
  expect(screen.queryByRole('button', { name: 'Clôturer' })).toBeNull()
  replies['GET /api/v1/maintenance/work-orders/o1 @e1'] = [200, { ...done, checked_at: '2026-03-10T12:00:00Z', checked_by: 'Paul', version: 4 }]
  fireEvent.click(accept)
  expect(await screen.findByRole('button', { name: 'Clôturer' })).toBeTruthy()
  expect(JSON.parse(String(sentTo('/check')[0][1]?.body))).toEqual({ version: 3, accepted: true })
})

test('un prestataire sur un équipement garanti demande un motif', async () => {
  const guarded = { ...job, status: 'a_planifier', assignee_kind: '', assignee_id: null, assignee: '', planned_on: null, warranty_until: '2027-01-31' }
  vi.stubGlobal('fetch', vi.fn())
  const week = { technicians: [{ id: 'u1', name: 'Jean' }], teams: [], suppliers: [{ id: 's1', name: 'Froid Service' }], planned: [], waiting: [] }
  pointOfSale('/ordres-de-travail/o1', ['work_order.view', 'work_order.plan'], { 'GET /api/v1/maintenance/work-orders/o1 @e1': [200, guarded], 'POST /api/v1/maintenance/work-orders/o1/plan @e1': [200, guarded] })
  const real = vi.mocked(fetch).getMockImplementation()!
  vi.mocked(fetch).mockImplementation((url, init) => (String(url).includes('/maintenance/planning?') ? Promise.resolve(Response.json(week)) : real(url, init)))
  fireEvent.click(await screen.findByRole('button', { name: 'Affecter et planifier' }))
  expect(screen.getByText(/sous garantie jusqu’au 31\/01\/2027/)).toBeTruthy()
  fireEvent.change(await screen.findByLabelText('Exécutant'), { target: { value: 'prestataire:s1' } })
  fill('Pourquoi un prestataire malgré la garantie ?', 'Panne hors garantie')
  fill('Date prévue', '2026-03-12')
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(sentTo('/plan').length).toBe(1))
  expect(JSON.parse(String(sentTo('/plan')[0][1]?.body))).toEqual({ version: 3, assignee_kind: 'prestataire', user_id: null, team_id: null, provider_id: 's1', provider_name: '', planned_on: '2026-03-12', warranty_reason: 'Panne hors garantie' })
})

test('glisser un ordre sur le planning l’affecte à la personne et au jour', async () => {
  pointOfSale('/planning-technique', ['work_order.view', 'work_order.plan'], { 'POST /api/v1/maintenance/work-orders/o1/plan @e1': [200, job] })
  const waiting = { ...job, status: 'a_planifier', assignee_kind: '', assignee_id: null, assignee: '', planned_on: null }
  const week = { technicians: [{ id: 'u1', name: 'Jean' }], teams: [], suppliers: [], planned: [], waiting: [waiting] }
  const real = vi.mocked(fetch).getMockImplementation()!
  vi.mocked(fetch).mockImplementation((url, init) => (String(url).includes('/maintenance/planning?') ? Promise.resolve(Response.json(week)) : real(url, init)))
  const card = await screen.findByRole('link', { name: /Réparer la fuite/ })
  const cells = within(screen.getByRole('row', { name: /Jean/ })).getAllByRole('cell')
  expect(cells.length).toBe(7)
  fireEvent.dragStart(card)
  fireEvent.dragOver(cells[2])
  fireEvent.drop(cells[2])
  await waitFor(() => expect(sentTo('/plan').length).toBe(1))
  const body = JSON.parse(String(sentTo('/plan')[0][1]?.body))
  expect(body).toMatchObject({ version: 3, assignee_kind: 'technicien', user_id: 'u1' })
  expect(new Date(`${body.planned_on}T12:00:00`).getDay()).toBe(3)
})

test('l’étiquette scannée mène au signalement sans droit sur les équipements', async () => {
  pointOfSale('/equipements/scan?code=EQ-1', ['maintenance_request.create'], reporting)
  expect(((await screen.findByLabelText('Lieu')) as HTMLInputElement).value).toBe('Étage 1 / 101')
  expect((screen.getByLabelText('Équipement (facultatif)') as HTMLSelectElement).value).toBe('q1')
})

const filters = {
  id: 'p1', name: 'Nettoyer les filtres', scope: 'famille', subject: 'Climatisation · Étage 2', interval: 3, unit: 'mois', meter_step: '250.00', assignee: 'Froid SA', next_due_on: '2026-04-10', followed: 2, late: 1,
  status: 'actif', version: 4, equipment_id: null, family_id: 'f1', location_id: 'l1', starts_on: '2026-01-10', anchor: 'prevue', lead_days: null, avoided_months: [7], priority: 'normale', expected_minutes: 45,
  parts: '', safety: '', assignee_kind: 'prestataire', user_id: null, team_id: null, contract_id: 'c1', provider_id: null, provider_name: '', tasks: [{ label: 'Laver', needs_photo: true }],
  targets: [
    { id: 'x1', name: 'Clim 201 (EQ-1)', location: 'Étage 2 / 201', next_due_on: '2026-04-10', meter_used: '120', meter_unit: 'heures', order: { id: 'o1', number: 'OT-1', status: 'planifie', missed: 2 } },
    { id: 'x2', name: 'Clim 202 (EQ-2)', location: 'Étage 2 / 202', next_due_on: '2026-04-10', meter_used: null, meter_unit: '', order: null },
  ],
  skips: [],
}
const foreseen: Reply = [200, {
  locations: [{ id: 'l1', path: 'Étage 2' }], families: [{ id: 'f1', name: 'Climatisation' }], equipment: [{ id: 'q1', name: 'Clim 201', code: 'EQ-1', location_id: 'l1', family_id: 'f1' }],
  technicians: [{ id: 'u1', name: 'Jean' }], teams: [], suppliers: [], contracts: [{ id: 'c1', name: 'Froid', supplier_name: 'Froid SA' }], currency: 'USD',
}]

test('plan d’entretien : passages, retard, et saut avec un motif', async () => {
  pointOfSale('/plans-entretien/p1', ['maintenance_plan.manage', 'work_order.view'], {
    'GET /api/v1/maintenance/plans/p1 @e1': [200, filters],
    'POST /api/v1/maintenance/plans/p1/skip @e1': [200, filters],
  })
  expect(await screen.findByText('tous les 3 mois ou toutes les 250 unités du compteur')).toBeTruthy()
  expect(screen.getByText('2 passages manqués')).toBeTruthy()
  expect(screen.getByText(/Compteur : 120 sur 250/)).toBeTruthy()
  expect(screen.getByText(/Aucun relevé de compteur/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Sauter un passage' }))
  fireEvent.change(screen.getByLabelText('Passage à sauter'), { target: { value: 'x2' } })
  fill('Motif', 'Hôtel complet')
  fireEvent.click(screen.getAllByRole('button', { name: 'Sauter un passage' })[1])
  await waitFor(() => expect(sentTo('/skip').length).toBe(1))
  expect(JSON.parse(String(sentTo('/skip')[0][1]?.body))).toEqual({ version: 4, reason: 'Hôtel complet', target_ids: ['x2'] })
})

test('nouveau plan : le rythme, les consignes et le prestataire du contrat', async () => {
  pointOfSale('/plans-entretien/nouveau', ['maintenance_plan.manage'], {
    'GET /api/v1/maintenance/plans/options @e1': foreseen,
    'POST /api/v1/maintenance/plans @e1': [201, filters],
    'GET /api/v1/maintenance/plans/p1 @e1': [200, filters],
  })
  fireEvent.change(await screen.findByLabelText('Travail à faire'), { target: { value: 'Laver les filtres' } })
  fireEvent.change(screen.getByLabelText('Équipement'), { target: { value: 'Clim 201 (EQ-1)' } })
  fill('Premier passage', '2026-04-10')
  fireEvent.click(screen.getByLabelText('juillet'))
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter une consigne' }))
  fill('Consigne 1', 'Laver')
  fireEvent.change(screen.getByLabelText('Exécutant'), { target: { value: 'contrat:c1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Créer' }))
  await waitFor(() => expect(sentTo('/maintenance/plans').length).toBe(1))
  expect(JSON.parse(String(sentTo('/maintenance/plans')[0][1]?.body))).toMatchObject({
    name: 'Laver les filtres', scope: 'equipement', equipment_id: 'q1', interval: 3, unit: 'mois', starts_on: '2026-04-10', meter_step: null, lead_days: null,
    avoided_months: [7], assignee_kind: 'prestataire', contract_id: 'c1', provider_id: null, tasks: [{ label: 'Laver', needs_photo: false }],
  })
})

test('contrôle obligatoire dépassé : le rapport se dépose avec ses réponses', async () => {
  const gas = {
    id: 'i1', name: 'Installation de gaz', equipment: '', equipment_out: false, location: 'Cuisine', body_id: null, body_name: 'Bureau Sûr', interval_months: 12, next_due_on: '2026-03-01', days_left: -9,
    note: '', order: null, reports: [], status: 'actif', archive_reason: '', version: 2,
  }
  pointOfSale('/controles', ['maintenance_contract.view', 'maintenance_contract.edit'], {
    'GET /api/v1/maintenance/inspections @e1': [200, [gas]],
    'POST /api/v1/maintenance/inspections/i1/reports @e1': [201, gas],
  })
  expect(await screen.findByText('Dépassé de 9 jours')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Déposer le rapport : Installation de gaz' }))
  const send = screen.getByRole('button', { name: 'Déposer le rapport' })
  expect(send.hasAttribute('disabled')).toBe(true)
  fireEvent.change(screen.getByLabelText('Rapport (PDF ou photo)'), { target: { files: [new File(['%PDF-'], 'gaz.pdf', { type: 'application/pdf' })] } })
  fill('Contrôle fait le', '2026-03-08')
  fireEvent.submit(send.closest('form')!)
  await waitFor(() => expect(sentTo('/reports').length).toBe(1))
  const body = sentTo('/reports')[0][1]?.body as FormData
  expect([body.get('version'), body.get('done_on'), body.get('outcome'), body.get('body_name'), body.has('next_due_on')]).toEqual(['2', '2026-03-08', 'conforme', 'Bureau Sûr', false])
})

test('tableau technique : un contrôle dépassé reste en tête', async () => {
  pointOfSale('/tableau-technique', ['work_order.view'], {
    'GET /api/v1/maintenance/board @e1': [200, {
      overdue_inspections: [{ kind: 'controle', id: 'i1', name: 'Gaz', due_on: '2026-03-01', days: -9 }], deadlines: [],
      new_requests: 0, late_requests: 0, late_orders: 0, blocked_places: 0, to_check: 0, broken_equipment: 0, requests: [], orders: [], checks: [], rooms: [], working: [],
    }],
  })
  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toContain('Un contrôle obligatoire est dépassé')
  // Sans le droit de voir les contrôles, pas de lien.
  expect(within(alert).queryByRole('link')).toBeNull()
})

test('ordre d’un contrôle obligatoire : pas de clôture sans rapport ; une consigne attend sa photo', async () => {
  const check = { ...job, kind: 'controle', status: 'termine', must_check: false, inspection: { id: 'i1', name: 'Gaz' }, plan: null, due_on: '2026-03-10', needs_report: true, missed: 0, expected_minutes: null }
  const rights = ['work_order.view', 'work_order.close', 'work_order.plan', 'work_order.execute', 'maintenance_contract.edit', 'maintenance_contract.view']
  pointOfSale('/ordres-de-travail/o1', rights, { 'GET /api/v1/maintenance/work-orders/o1 @e1': [200, check] })
  expect(await screen.findByText(/ne se clôture pas sans le rapport/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Clôturer' })).toBeNull()
  cleanup()
  const running = { ...check, status: 'en_cours', working: true, tasks: [{ id: 't1', label: 'Filtre propre', state: 'faite', needs_photo: true }] }
  pointOfSale('/ordres-de-travail/o1', rights, { 'GET /api/v1/maintenance/work-orders/o1 @e1': [200, running] })
  fireEvent.click(await screen.findByRole('button', { name: 'Terminer' }))
  expect(screen.getByRole('alert').textContent).toContain('demande une photo')
})

const underway = {
  ...job, status: 'en_cours', working: true, started_at: '2026-03-10T08:00:00Z', plan: null, inspection: null, due_on: null, needs_report: false, missed: 0, expected_minutes: null, tasks: [], to_capitalise: false, purchases: [],
  parts: [{ id: 'k1', label: 'Joint', unit: 'piece', quantity: '3.000000', used: '3.000000', in_stock: true, warehouse: 'Réserve' }],
}

test('une pièce sort du dépôt choisi, puis le reste y revient', async () => {
  pointOfSale('/ordres-de-travail/o1', ['work_order.view', 'work_order.execute'], {
    'GET /api/v1/maintenance/work-orders/o1 @e1': [200, underway],
    'GET /api/v1/maintenance/parts/options @e1': [200, { departments: [], items: [{ id: 's1', code: 'VIS', name: 'Vis', unit: 'piece', places: [{ warehouse_id: 'd1', name: 'Réserve', quantity: '8.000000' }] }] }],
    'POST /api/v1/maintenance/work-orders/o1/parts @e1': [201, underway],
    'PUT /api/v1/maintenance/work-orders/o1/parts/k1 @e1': [200, underway],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Ajouter une pièce' }))
  fireEvent.change(await screen.findByLabelText('Article'), { target: { value: 'Vis (VIS)' } })
  expect(screen.getByRole('option', { name: 'Réserve (reste 8 pièce(s))' })).toBeTruthy()
  fill('Quantité (pièce(s))', '2,5')
  fireEvent.click(screen.getByRole('button', { name: 'Sortir du stock' }))
  await waitFor(() => expect(sentTo('/work-orders/o1/parts').length).toBe(1))
  const body = JSON.parse(String(sentTo('/work-orders/o1/parts')[0][1]?.body))
  expect(body).toMatchObject({ item_id: 's1', warehouse_id: 'd1', quantity: '2.5' })
  expect(body.operation_id).toBeTruthy()
  // Le technicien ne voit ni coût, ni demande d'achat sans le droit d'en créer.
  expect(screen.queryByText('Coût de l’intervention')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Demander une pièce aux achats' })).toBeNull()
  // Le formulaire se referme quand la pièce est sortie.
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Sortir du stock' })).toBeNull())
  fireEvent.click(screen.getByRole('button', { name: 'Pas tout utilisé : Joint' }))
  fill('Quantité vraiment utilisée', '1')
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  const returned = () => vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith('/parts/k1'))?.[1]
  await waitFor(() => expect(returned()).toBeTruthy())
  expect(returned()?.method).toBe('PUT')
  expect(JSON.parse(String(returned()?.body))).toEqual({ used: '1' })
})

test('une pièce absente se demande aux achats', async () => {
  pointOfSale('/ordres-de-travail/o1', ['work_order.view', 'work_order.execute', 'purchase_request.create'], {
    'GET /api/v1/maintenance/work-orders/o1 @e1': [200, { ...underway, purchases: [{ id: 'p1', request_id: 'r1', number: 'DA-1', label: 'Courroie', status: 'soumise', arrived_at: null }] }],
    'GET /api/v1/maintenance/parts/options @e1': [200, { items: [], departments: [{ id: 'g1', name: 'Technique' }] }],
    'POST /api/v1/maintenance/work-orders/o1/part-requests @e1': [201, underway],
  })
  expect(await screen.findByText('À valider')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Demander une pièce aux achats' }))
  fireEvent.change(await screen.findByLabelText('Nom de la pièce'), { target: { value: 'Filtre' } })
  fill('Date de besoin', '2099-01-05')
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la demande d’achat' }))
  await waitFor(() => expect(sentTo('/part-requests').length).toBe(1))
  expect(JSON.parse(String(sentTo('/part-requests')[0][1]?.body))).toMatchObject({ department_id: 'g1', needed_on: '2099-01-05', urgent: false, lines: [{ label: 'Filtre', quantity: '1' }] })
})

test('le coût dit ce qui n’a pas de prix, et la clôture signale une grosse réparation', async () => {
  const over = { ...underway, status: 'termine', working: false, must_check: false }
  pointOfSale('/ordres-de-travail/o1', ['work_order.view', 'work_order.close', 'maintenance_report.view'], {
    'GET /api/v1/maintenance/work-orders/o1 @e1': [200, over],
    'GET /api/v1/maintenance/work-orders/o1/costs @e1': [200, {
      currency: 'USD', final: false, minutes: 90, hourly_rate: null, labour: null, parts: '54.00', provider: null, total: '54.00', missing: ['main_d_oeuvre'],
      part_lines: [{ id: 'k1', label: 'Joint', unit: 'piece', used: '3.000000', unit_cost: '18.00', total: '54.00' }], expenses: [],
    }],
    'GET /api/v1/maintenance/provider-invoices @e1': [200, [{ id: 'v1', number: 'F-1', supplier: 'Froid', invoiced_on: '2026-03-01', currency: 'USD', amount: '116.00', left: '50.00' }]],
    'POST /api/v1/maintenance/work-orders/o1/expenses @e1': [201, over],
    'POST /api/v1/maintenance/work-orders/o1/close @e1': [200, over],
  })
  expect(await screen.findByText(/Le taux horaire de l’établissement n’est pas fixé/)).toBeTruthy()
  expect(screen.getByText('Sans prix')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter un montant du prestataire' }))
  fireEvent.change(await screen.findByLabelText('Origine du montant'), { target: { value: 'v1' } })
  expect((screen.getByLabelText('Montant (USD)') as HTMLInputElement).value).toBe('50.00')
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(sentTo('/expenses').length).toBe(1))
  expect(JSON.parse(String(sentTo('/expenses')[0][1]?.body))).toEqual({ amount: '50.00', label: '', invoice_id: 'v1' })
  fireEvent.click(screen.getByLabelText(/étudier comme immobilisation/))
  fireEvent.click(screen.getByRole('button', { name: 'Clôturer' }))
  await waitFor(() => expect(sentTo('/close').length).toBe(1))
  expect(JSON.parse(String(sentTo('/close')[0][1]?.body))).toEqual({ version: 3, to_capitalise: true })
})

test('les indicateurs disent « aucune mesure » plutôt que zéro', async () => {
  const sums = { labour: '9.00', parts: '18.00', provider: '40.00', total: '67.00', orders: 1, incomplete: 1 }
  pointOfSale('/couts-maintenance', ['maintenance_report.view'], {
    'GET /api/v1/maintenance/reports @e1': [200, {
      start: '2026-01-01', end: '2026-03-31', currency: 'USD', takeup_minutes: null, takeup_count: 0, repair_minutes: 95, repair_count: 2, preventive_due: 300, preventive_on_time: 299, preventive_skipped: 1, lost_nights: 4,
      rooms: [{ name: '101', nights: 4 }], costs: sums, kinds: [{ kind: 'correctif', ...sums }], repeated: [], to_capitalise: [],
      equipment: [{ id: 'q1', code: 'EQ-1', name: 'Chaudière', orders: 1, cost: '67.00', total: '250.00', purchase_value: '500.00', incomplete: 0 }],
    }],
  })
  expect(await screen.findByText('Aucune mesure')).toBeTruthy()
  expect(screen.getByText('1 h 35')).toBeTruthy()
  // 299 sur 300 : pas encore 100 %.
  expect(screen.getByText('99 %')).toBeTruthy()
  expect(screen.getByText('50 %')).toBeTruthy()
  expect(screen.getByText(/1 ordre a une part sans prix/)).toBeTruthy()
  expect((screen.getByLabelText('Du') as HTMLInputElement).value).toBe('2026-01-01')
})

// Événements (EV-L1).

const hall = { space_id: 's1', name: 'Salle A', state: 'libre', capacity: 100, setup_minutes: 60, teardown_minutes: 30, conflicts: [], nearest: [], warnings: [] }
const feastOptions = { today: '2027-03-01', currency: 'USD', option_days: 7, owners: [{ id: 'u9', name: 'Lise T' }] }
const feastSlot = {
  id: 'k1', space_id: 's1', space: 'Salle A', layout: 'banquet', guests: 80, starts_at: '2027-03-10T18:00', ends_at: '2027-03-10T23:00', setup_minutes: 60,
  teardown_minutes: 30, business_date: '2027-03-10', state: 'demande', resources: [], warnings: ['bruit'], version: 1,
}
const feast = {
  id: 'b1', number: 'EV-H-2027-00001', title: 'Mariage Kabeya', type: 'mariage', customer: 'Aline Kabeya', customer_id: 'c1', starts_on: '2027-03-10', ends_on: '2027-03-10',
  expected: 80, owner: 'Lise T', owner_id: 'u9', spaces: ['Salle A'], status: 'demande', option_until: null, second_rank: false, contact_name: '', contact_phone: '',
  source: '', notes: '', lost_reason: '', created_at: '2027-03-01T09:00', created_by: 'Lise T', slots: [feastSlot], default_until: '2027-03-08T09:00', version: 2, quotes: [],
  contract: null, confirmed_at: null, confirmed_by: '', unpaid_reason: '', guaranteed: null, guaranteed_until: '2027-03-03', present: null, cancelled_at: null, cancel_reason: '', penalty_invoice: null, invoice: null,
}
const availableAt = (start: string, end: string) => `GET /api/v1/events/availability?${new URLSearchParams({ starts_at: start, ends_at: end, layout: 'banquet', guests: '80' })} @e1`

test('un créneau tracé ouvre un dossier, qui propose l’heure libre la plus proche', async () => {
  const taken = { ...hall, state: 'occupe', conflicts: [{ label: 'Gala', kind: 'evenement', starts_at: '2027-03-10T15:00', ends_at: '2027-03-10T20:00' }], nearest: [{ starts_at: '2027-03-10T21:00', ends_at: '2027-03-11T02:00' }] }
  pointOfSale('/banquets/dossiers/nouveau?space=s1&start=2027-03-10T18%3A00&end=2027-03-10T23%3A00', ['event.view', 'event.create', 'event.edit'], {
    'GET /api/v1/events/options @e1': [200, feastOptions],
    [availableAt('2027-03-10T18:00', '2027-03-10T23:00')]: [200, { spaces: [taken], resources: [{ id: 'r1', name: 'Chaises', quantity: 100, left: 90 }] }],
    [availableAt('2027-03-10T21:00', '2027-03-11T02:00')]: [200, { spaces: [hall], resources: [{ id: 'r1', name: 'Chaises', quantity: 100, left: 100 }] }],
    'GET /api/v1/socle/customers?q=kab @e1': [200, { results: [{ id: 'c1', name: 'Aline Kabeya', number: 'C-1' }] }],
    'POST /api/v1/events/bookings @e1': [201, feast],
    'GET /api/v1/events/bookings/b1 @e1': [200, feast],
  })
  fireEvent.change(await screen.findByLabelText('Client'), { target: { value: 'kab' } })
  fireEvent.click(await screen.findByRole('button', { name: /Aline Kabeya/ }))
  fill('Nom de l’événement', 'Mariage Kabeya')
  fill('Personnes attendues', '80')
  expect(await screen.findByText(/Gala/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '10/03/2027 21:00' }))
  expect(await screen.findByText('Libre')).toBeTruthy()
  fill('Chaises (reste 100)', '80')
  fireEvent.click(screen.getByRole('button', { name: 'Créer' }))
  expect(await screen.findByRole('button', { name: 'Poser l’option' })).toBeTruthy()
  const body = JSON.parse(String(sentTo('/events/bookings')[0][1]?.body))
  expect(body).toMatchObject({ customer_id: 'c1', expected: 80, starts_on: '2027-03-10', slot: { space_id: 's1', guests: 80, starts_at: '2027-03-10T21:00', ends_at: '2027-03-11T02:00', setup_minutes: null, resources: [{ resource_id: 'r1', quantity: 80 }] } })
})

test('un dossier prend une option, au second rang si on l’accepte', async () => {
  const replies = pointOfSale('/banquets/dossiers/b1', ['event.view', 'event.edit'], {
    'GET /api/v1/events/options @e1': [200, feastOptions],
    'GET /api/v1/events/bookings/b1 @e1': [200, feast],
    'POST /api/v1/events/bookings/b1/option @e1': [409, { code: 'ESPACE_OCCUPE', message: '« Salle A » est prise.', fields: {} }],
  })
  expect(await screen.findByText('Se termine après l’heure limite de bruit.')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Poser l’option' }))
  expect(await screen.findByText('« Salle A » est prise.')).toBeTruthy()
  const waiting = { ...feast, status: 'option', second_rank: true, option_until: '2027-03-08T09:00', version: 3, slots: [{ ...feastSlot, state: 'second_rang' }] }
  replies['POST /api/v1/events/bookings/b1/option @e1'] = [200, waiting]
  replies['GET /api/v1/events/bookings/b1 @e1'] = [200, waiting]
  fireEvent.click(screen.getByLabelText('Si l’espace est pris, se mettre au second rang'))
  fireEvent.click(screen.getByRole('button', { name: 'Poser l’option' }))
  expect(await screen.findByText('Option jusqu’au 08/03/2027 09:00')).toBeTruthy()
  expect(screen.getAllByText('Second rang').length).toBe(2)
  expect(JSON.parse(String(sentTo('/option').at(-1)![1]?.body))).toEqual({ version: 2, until: '2027-03-08T09:00', second_rank: true })
})

test('le calendrier montre une grande salle prise sur la ligne de ses moitiés', async () => {
  const space = (id: string, name: string, part_ids: string[] = []) => ({ id, code: id, name, is_composite: part_ids.length > 0, part_ids, status: 'actif', sellable: true })
  const slot = {
    id: 'k1', booking_id: 'b1', number: 'EV-1', title: 'Gala', customer: 'Aline Kabeya', state: 'option', space_id: 'ab', space_ids: ['a', 'b'], starts_at: '2027-03-10T18:00',
    ends_at: '2027-03-11T00:00', held_from: '2027-03-10T17:00', held_to: '2027-03-11T01:00', guests: 80, option_until: '2027-03-08T09:00', version: 1,
  }
  const data = { now: '2027-03-10T09:00', spaces: [space('a', 'Salle A'), space('b', 'Salle B'), space('c', 'Jardin'), space('ab', 'Grande salle', ['a', 'b'])], slots: [slot] }
  pointOfSale('/banquets?vue=semaine&jour=2027-03-10', ['event.view'], {
    'GET /api/v1/events/calendar?start=2027-03-08&end=2027-03-14 @e1': [200, data],
    'GET /api/v1/events/calendar?start=2027-03-10&end=2027-03-11 @e1': [200, data],
  })
  // Finir à minuit n'occupe pas le jour suivant.
  expect((await screen.findAllByRole('button', { name: /Gala, Option/ })).length).toBe(3)
  fireEvent.click(screen.getByRole('button', { name: 'Voir le 10/03/2027' }))
  const garden = await screen.findByRole('group', { name: 'Jardin' })
  expect(within(garden).queryByRole('button')).toBeNull()
  fireEvent.click(within(screen.getByRole('group', { name: 'Salle B' })).getByRole('button', { name: /Gala/ }))
  expect(screen.getByRole('link', { name: 'Ouvrir le dossier' }).getAttribute('href')).toBe('/banquets/dossiers/b1')
  expect(screen.getByText('Occupé, montage et démontage compris : 10/03/2027 17:00 – 11/03/2027 01:00')).toBeTruthy()
})

test('une réunion de salles se crée avec ses parties, ses capacités et ses prix', async () => {
  const room = (id: string, name: string) => ({
    id, code: id, name, is_composite: false, part_ids: [], area: null, features: '', opens_at: null, closes_at: null, quiet_from: null, layouts: [], rates: [], photos: [],
    has_plan: false, status: 'actif', sellable: true, version: 1,
  })
  pointOfSale('/banquets/espaces', ['event.view', 'event_space.manage'], {
    'GET /api/v1/events/options @e1': [200, feastOptions],
    'GET /api/v1/events/spaces @e1': [200, [room('a', 'Salle A'), room('b', 'Salle B')]],
    'POST /api/v1/events/spaces @e1': [201, room('ab', 'Grande salle')],
  })
  expect((await screen.findAllByText('Aucune capacité : cet espace ne peut pas encore être réservé.')).length).toBe(2)
  fireEvent.click(screen.getByRole('button', { name: 'Nouvel espace' }))
  fill('Code', 'AB')
  fill('Nom', 'Grande salle')
  fireEvent.click(screen.getByLabelText('C’est la réunion de plusieurs espaces'))
  fireEvent.click(screen.getByLabelText('Salle A'))
  fireEvent.click(screen.getByLabelText('Salle B'))
  const banquet = within(screen.getByRole('group', { name: 'Banquet' }))
  fireEvent.change(banquet.getByLabelText('Banquet : places'), { target: { value: '220' } })
  fireEvent.change(banquet.getByLabelText('Montage (minutes)'), { target: { value: '90' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter un prix' }))
  fill('Prix (USD)', '500,5')
  fireEvent.click(screen.getByLabelText('samedi'))
  fireEvent.click(screen.getByRole('button', { name: 'Créer' }))
  await waitFor(() => expect(sentTo('/events/spaces').length).toBe(1))
  expect(JSON.parse(String(sentTo('/events/spaces')[0][1]?.body))).toMatchObject({
    code: 'AB', is_composite: true, part_ids: ['a', 'b'], layouts: [{ layout: 'banquet', capacity: 220, setup_minutes: 90, teardown_minutes: 0 }],
    rates: [{ unit: 'journee', price: '500.5', weekdays: [6], starts_on: null }],
  })
})

const feastDish = { id: 's1', family: 'restauration', label: 'Menu Fleuve', per_person: true, unit_price: '45.00', cost: '18.00', sales_family: 'restauration', status: 'actif', version: 1 }
const feastSound = { id: 's2', family: 'materiel', label: 'Sonorisation', per_person: false, unit_price: '300.00', cost: null, sales_family: 'services', status: 'actif', version: 1 }
const feastOffers = {
  currency: 'USD', quote_days: 15, today: '2027-03-01', sales_families: [{ code: 'restauration', name: 'Restauration' }, { code: 'services', name: 'Services' }],
  services: [feastDish, feastSound], terms: [{ id: 't1', name: 'Mariages', schedule: [], cancellation: [], rules: '', conditions: '', is_default: true, status: 'actif', version: 1 }],
  packages: [{ id: 'p1', name: 'Journée', status: 'actif', version: 1, lines: [{ id: 'l1', service_id: 's1', label: 'Menu Fleuve', quantity: '1.000', unit_price: '40.00' }, { id: 'l2', service_id: 's2', label: 'Sonorisation', quantity: '1.000', unit_price: null }] }],
}
const feastQuote = {
  id: 'q1', number: 1, status: 'brouillon', currency: 'USD', total: '0.00', valid_until: null, sent_at: null, accepted_at: null, booking_id: 'b1', booking_number: 'EV-H-2027-00001',
  booking_title: 'Mariage Kabeya', booking_status: 'option', customer: 'Aline Kabeya', customer_email: '', guests: 80, note: '', terms_id: 't1', terms_name: 'Mariages', lines: [],
  total_ht: '0.00', total_discount: '0.00', total_lodging: '0.00', taxes: [], margin: null, changes: [], needs_approval: false, decrease: null, discount_approved: false, approval_note: '', outdated: false,
  has_open_version: true, has_document: false, has_contract: false, has_agreement: false, closed_reason: '', accepted_name: '', agreement_kind: '', document_sha256: '', sendings: [], version: 3,
}
const feastRoom = { space: 'Salle A', starts_at: '2027-03-10T18:00', ends_at: '2027-03-10T23:00', on_date: '2027-03-10', unit: 'soiree', season: '', quantity: '1', unit_price: '500.00' }

test('un devis se remplit d’une salle et d’un forfait, puis s’enregistre', async () => {
  const replies = pointOfSale('/banquets/dossiers/b1', ['event.view', 'event_quote.create', 'event_quote.send'], {
    'GET /api/v1/events/options @e1': [200, feastOptions],
    'GET /api/v1/events/bookings/b1 @e1': [200, { ...feast, status: 'option' }],
    'POST /api/v1/events/bookings/b1/quotes @e1': [201, feastQuote],
    'GET /api/v1/events/quotes/q1 @e1': [200, feastQuote],
    'GET /api/v1/events/offers @e1': [200, feastOffers],
    'GET /api/v1/events/bookings/b1/room-prices @e1': [200, [feastRoom]],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Préparer un devis' }))
  fireEvent.change(await screen.findByLabelText('Ajouter une salle du dossier'), { target: { value: '0' } })
  fill('Ajouter un forfait', 'p1')
  // 500 pour la salle, 80 repas à 40 et la sonorisation à 300.
  expect(screen.getByText(/Total hors taxe estimé/).textContent!.replace(/\s/g, ' ')).toContain('4 000,00 USD')
  const dish = within(screen.getByRole('group', { name: 'Menu Fleuve' }))
  // Sans le droit de voir les marges, aucun coût n'est demandé.
  expect(dish.queryByLabelText('Coût unitaire (USD)')).toBeNull()
  fireEvent.change(dish.getByLabelText('Remise (%)'), { target: { value: '12,5' } })
  expect(screen.getByText('Enregistrez d’abord vos modifications.')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Figer et envoyer' }).hasAttribute('disabled')).toBe(true)
  const saved = { ...feastQuote, needs_approval: true, total: '4176.00', version: 4 }
  replies['PATCH /api/v1/events/quotes/q1 @e1'] = [200, saved]
  replies['GET /api/v1/events/quotes/q1 @e1'] = [200, saved]
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer le brouillon' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Demander l’accord' }).hasAttribute('disabled')).toBe(false))
  const body = JSON.parse(String(vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'PATCH')![1]?.body))
  expect(body).toMatchObject({ version: 3, guests: 80, valid_until: null, terms_id: 't1' })
  expect(body.lines).toMatchObject([
    { service_id: null, family: 'salle', on_date: '2027-03-10', quantity: '1', unit_price: '500', sales_family: 'services', discount_percent: '0' },
    { service_id: 's1', package: 'Journée', per_person: true, unit_price: '40', discount_percent: '12.5' },
    { service_id: 's2', package: 'Journée', unit_price: '300' },
  ])
  expect('cost' in body.lines[1]).toBe(false)
})

test('un devis envoyé se compare, puis reçoit l’accord écrit du client', async () => {
  const side = (unit_price: string, total_ht: string) => ({ label: 'Menu Fleuve', count: '80.000', unit_price, discount_percent: '0.00', on_date: null, total_ht })
  const sent = {
    ...feastQuote, id: 'q2', number: 2, status: 'envoye', has_open_version: false, has_document: true, sent_at: '2027-03-01T10:00', valid_until: '2027-03-16', total: '4176.00',
    total_ht: '3600.00', taxes: [{ name: 'TVA 16 %', amount: '576.00' }], margin: { cost: '1440.00', margin: '2160.00', percent: '60.00', unknown: 1 },
    changes: [{ change: 'changee', before: side('40.00', '3200.00'), after: side('45.00', '3600.00') }],
    sendings: [{ id: 'z1', channel: 'email', email: 'aline@exemple.test', status: 'echec', sent_at: null, created_at: '2027-03-01T10:00', sent_by: 'Lise T' }],
  }
  const replies = pointOfSale('/banquets/devis/q2', ['event.view', 'event_quote.create', 'event_quote.send', 'event_quote.view_margin'], {
    'GET /api/v1/events/quotes/q2 @e1': [200, sent],
    'POST /api/v1/events/quotes/q2/accept @e1': [409, { code: 'ESPACE_OCCUPE', message: 'La salle est prise.', fields: {} }],
  })
  expect(await screen.findByText('Changements depuis la version 1')).toBeTruthy()
  expect(screen.getByText(/Avant/).textContent!.replace(/\s/g, ' ')).toContain('40,00 USD')
  expect(screen.getByText('Échec')).toBeTruthy()
  expect(screen.getByText(/1 ligne sans coût/)).toBeTruthy()
  const accept = screen.getByRole('button', { name: 'Enregistrer l’accord' })
  expect(accept.hasAttribute('disabled')).toBe(true)
  fill('Forme de l’accord', 'accord_joint')
  fill('Nom de la personne qui donne son accord', 'Aline Kabeya')
  fireEvent.change(screen.getByLabelText('Accord du client (PDF ou photo)'), { target: { files: [new File(['%PDF'], 'accord.pdf', { type: 'application/pdf' })] } })
  fireEvent.click(accept)
  expect(await screen.findByText('La salle est prise.')).toBeTruthy()
  const form = sentTo('/accept')[0][1]!.body as FormData
  expect([form.get('version'), form.get('kind'), form.get('name'), (form.get('file') as File).name]).toEqual(['3', 'accord_joint', 'Aline Kabeya', 'accord.pdf'])
  const signed = { ...sent, status: 'accepte', accepted_at: '2027-03-02T10:00', accepted_name: 'Aline Kabeya', agreement_kind: 'accord_joint', has_contract: true, has_agreement: true, version: 4 }
  replies['POST /api/v1/events/quotes/q2/accept @e1'] = [200, signed]
  replies['GET /api/v1/events/quotes/q2 @e1'] = [200, signed]
  fireEvent.click(accept)
  expect(await screen.findByRole('button', { name: 'Ouvrir le contrat' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Enregistrer l’accord' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Préparer la version suivante' })).toBeTruthy()
})

test('les premières conditions partent d’un exemple à régler', async () => {
  const replies = pointOfSale('/banquets/offres?view=conditions', ['event.view', 'event_config.manage'], { 'GET /api/v1/events/offers @e1': [200, { ...feastOffers, terms: [] }] })
  fireEvent.click(await screen.findByRole('button', { name: 'Nouvelles conditions' }))
  expect(screen.getByText(/sont des exemples/)).toBeTruthy()
  fill('Nom', 'Mariages')
  const second = within(screen.getByRole('group', { name: 'Acompte 2' }))
  fireEvent.change(second.getByLabelText('Jours avant l’événement'), { target: { value: '45' } })
  fireEvent.click(screen.getByRole('button', { name: 'Retirer : Tranche 2' }))
  replies['POST /api/v1/events/terms @e1'] = [201, feastOffers]
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(sentTo('/events/terms').length).toBe(1))
  expect(JSON.parse(String(sentTo('/events/terms')[0][1]?.body))).toEqual({
    name: 'Mariages', is_default: true, rules: '', conditions: '',
    schedule: [{ percent: '40', moment: 'signature', days: null }, { percent: '40', moment: 'avant', days: 45 }],
    cancellation: [{ from_days: 61, kind: 'acompte', percent: null }, { from_days: 0, kind: 'pourcentage', percent: '100' }],
  })
})

// Événements : acomptes, confirmation, annulation, facture.

const due = { id: 'i1', kind: 'signature', percent: '40', due_on: '2027-03-01', currency: 'USD', amount: '1252.80', left: '1252.80', state: 'a_venir' }
const feastContract = {
  quote_id: 'q1', number: 1, currency: 'USD', total: '3132.00', received: '0.00', missing: '1252.80', deposits: [], reminders: [],
  instalments: [due, { ...due, id: 'i2', kind: 'apres', percent: null, due_on: null, amount: '1879.20', left: '1879.20', state: 'solde' }],
  penalty: { days: 9, kind: 'pourcentage', percent: '100', amount: '3132.00' },
}
const signed = { ...feast, status: 'option', option_until: '2027-03-08T09:00', contract: feastContract }

test('un dossier se confirme avec son acompte ; sans lui, seul un responsable le peut', async () => {
  const rights = ['event.view', 'event.edit', 'event.confirm', 'event.cancel']
  pointOfSale('/banquets/dossiers/b1', rights, { 'GET /api/v1/events/bookings/b1 @e1': [200, signed] })
  expect(await screen.findByText(/Il manque 1.252,80 USD sur l’acompte demandé/)).toBeTruthy()
  expect(screen.getByText(/demandez à un responsable/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: /^Confirmer/ })).toBeNull()
  // La pénalité se lit avant d'annuler ; la lever n'est pas proposé.
  expect(screen.getByRole('button', { name: /Annuler et facturer 3.132,00 USD/ })).toBeTruthy()
  expect(screen.queryByLabelText('Lever la pénalité')).toBeNull()
  cleanup()
  const confirmed = { ...signed, status: 'confirme', option_until: null, confirmed_at: '2027-03-01T10:00', confirmed_by: 'Max T', unpaid_reason: 'Ambassade', guaranteed: 80, version: 3 }
  const replies = pointOfSale('/banquets/dossiers/b1', [...rights, 'event.override'], {
    'GET /api/v1/events/bookings/b1 @e1': [200, signed], 'POST /api/v1/events/bookings/b1/confirm @e1': [200, confirmed],
    'POST /api/v1/events/bookings/b1/cancel @e1': [200, confirmed],
  })
  fireEvent.change(await screen.findByLabelText('Pourquoi confirmer sans l’acompte'), { target: { value: 'Ambassade' } })
  replies['GET /api/v1/events/bookings/b1 @e1'] = [200, confirmed]
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer sans l’acompte' }))
  expect(await screen.findByText('Confirmé sans l’acompte demandé : Ambassade')).toBeTruthy()
  expect(JSON.parse(String(sentTo('/confirm').at(-1)![1]?.body))).toEqual({ version: 2, reason: 'Ambassade' })
  // Confirmé : ni option ni « perdu », mais un nombre garanti.
  expect(screen.queryByRole('button', { name: 'Marquer comme perdu' })).toBeNull()
  expect(screen.getByRole('heading', { name: 'Nombre garanti' })).toBeTruthy()
  fireEvent.click(screen.getByLabelText('Lever la pénalité'))
  fill('Pourquoi l’événement s’annule', 'Report')
  fireEvent.click(screen.getByRole('button', { name: 'Annuler l’événement' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/cancel').at(-1)![1]?.body))).toEqual({ version: 3, reason: 'Report', waive: true }))
})

test('un acompte s’encaisse depuis le dossier, et une échéance se relance', async () => {
  pointOfSale('/banquets/dossiers/b1', ['event.view', 'event.edit', 'payment.create', 'payment.view'], {
    'GET /api/v1/events/bookings/b1 @e1': [200, signed],
    'GET /api/v1/socle/payment-methods @e1': [200, [{ id: 'm1', code: 'MM', name: 'Mobile money', kind: 'mobile_money', currency: 'USD', comment_required: false }]],
    'POST /api/v1/socle/payments @e1': [201, { id: 'p1' }],
    'POST /api/v1/events/instalments/i1/remind @e1': [204, null],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Enregistrer un acompte' }))
  await screen.findByRole('option', { name: 'Mobile money (USD)' })
  fireEvent.click(await screen.findByRole('button', { name: 'Enregistrer l\'encaissement' }))
  await vi.waitFor(() => expect(sentTo('/socle/payments')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/socle/payments')[0][1]?.body))).toMatchObject({ customer_id: 'c1', amount: '1252.80', origin_type: 'event_booking', origin_id: 'b1' })
  // Le solde se règle sur la facture : il ne se relance pas.
  fireEvent.click(await screen.findByRole('button', { name: 'Relancer : À la signature, 01/03/2027' }))
  fill('E-mail (vide : celui de la fiche du client)', 'aline@example.org')
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la relance' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/instalments/i1/remind')[0][1]?.body))).toEqual({ email: 'aline@example.org', message: '' }))
  expect(screen.queryByRole('button', { name: /Relancer : Solde/ })).toBeNull()
})

test('le compte compare le prévu et le réel, puis émet la facture relue', async () => {
  const account = {
    status: 'confirme', version: 4, title: 'Mariage Kabeya', number: 'EV-H-2027-00001', starts_on: '2027-03-10', can_finish: true, guaranteed: 80, present: null, guests: 80, needs_return: true, returned: false, return_note: '',
    currency: 'USD', quote_total: '3132.00', lodging: [{ label: 'Chambres', on_date: null, count: '4' }], taxes: [{ name: 'TVA', amount: '432.00' }], total_ht: '2700.00', total: '3132.00',
    lines: [{ supplement_id: null, label: 'Menu', on_date: null, per_person: true, unit_price: '25.00', discount_percent: '0', planned: '80', planned_ht: '2000.00', count: '80', total_ht: '2000.00' }],
    deposits: [], paid: '1252.80', left: '1879.20',
  }
  const done = { ...account, status: 'termine', version: 5, needs_return: false, returned: true, present: 86, guests: 86, total: '3306.00', left: '2053.20', lines: [{ ...account.lines[0], count: '86', total_ht: '2150.00' }] }
  const replies = pointOfSale('/banquets/dossiers/b1/compte', ['event.view', 'event.bill', 'invoice.view'], {
    'GET /api/v1/events/bookings/b1/account @e1': [200, account], 'GET /api/v1/events/offers @e1': [200, feastOffers],
    'POST /api/v1/events/bookings/b1/finish @e1': [200, done], 'POST /api/v1/events/bookings/b1/charges @e1': [201, account],
    'POST /api/v1/events/bookings/b1/invoice @e1': [201, { ...done, status: 'clos' }],
    'GET /api/v1/events/bookings/b1 @e1': [200, { ...signed, status: 'clos', invoice: { id: 'f1', number: 'F-1', status: 'partiellement_payee', currency: 'USD', total: '3306.00', left: '2053.20' } }],
  })
  expect(await screen.findByText('Pour information, facturé par l’hôtel : 4 × Chambres.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Émettre/ })).toBeNull()
  await screen.findByLabelText('Famille de vente (taxes)')
  fill('Désignation', 'Heure de salle')
  fill('Quantité', '1,5')
  fill('Prix unitaire (USD)', '50')
  fill('Famille de vente (taxes)', 'services')
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter au compte' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/charges')[0][1]?.body))).toMatchObject({ label: 'Heure de salle', quantity: '1.5', unit_price: '50', sales_family: 'services' }))
  replies['GET /api/v1/events/bookings/b1/account @e1'] = [200, done]
  fill('Personnes venues', '86')
  fireEvent.click(screen.getByLabelText('Tout le matériel est compté et rentré'))
  fireEvent.click(screen.getByRole('button', { name: 'Terminer l’événement' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/finish')[0][1]?.body))).toEqual({ version: 4, present: 86, returned: true, return_note: '' }))
  fireEvent.click(await screen.findByRole('button', { name: /Émettre la facture de 3.306,00 USD/ }))
  expect(await screen.findByText(/reste 2.053,20 USD/)).toBeTruthy()
  expect(JSON.parse(String(sentTo('/invoice')[0][1]?.body))).toEqual({ version: 5, total: '3306.00' })
  expect(screen.getByRole('link', { name: 'F-1' }).getAttribute('href')).toBe('/factures/f1')
})

test('les échéances montrent les acomptes en retard et les options', async () => {
  const late = { ...due, state: 'depassee', booking_id: 'b1', number: 'EV-1', title: 'Mariage Kabeya', customer: 'Aline Kabeya' }
  pointOfSale('/banquets/echeances', ['event.view'], { 'GET /api/v1/events/due @e1': [200, { instalments: [late], options: [{ ...signed, title: 'Gala' }] }] })
  expect(await screen.findByText('En retard')).toBeTruthy()
  expect(screen.getByRole('link', { name: 'Gala' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Relancer/ })).toBeNull()
})

const line = (values: object) => ({ kind: 'prestation', key: 'l1', team: '', label: 'Menu', quantity: '80', space: '', space_id: null, layout: '', starts_at: null, ends_at: null, held_from: null, held_to: null, on_date: null, done: null, ...values })
const kitchen = {
  team: 'cuisine', number: 2, mine: true, read: false, acks: [], members: [{ id: 'u1', name: 'Awa T' }],
  entries: [line({ kind: 'allergie', key: 'a1', label: 'Arachides', quantity: '3' }), line({ kind: 'personnes', key: 'personnes', label: '', quantity: '86' }), line({ quantity: '86' }), line({ kind: 'etape', key: 's1', label: 'Envoi du dessert', quantity: null, starts_at: '2027-03-10T22:00' })],
  changes: [{ change: 'changee', before: line({}), after: line({ quantity: '86' }) }, { change: 'retiree', before: line({ key: 'l2', label: 'Cocktail' }), after: null }],
}
const sheet = {
  booking_id: 'b1', booking_number: 'EV-1', title: 'Mariage Kabeya', type: 'mariage', status: 'confirme', starts_on: '2027-03-10', ends_on: '2027-03-10', customer: 'Aline Kabeya', contact_name: 'Jean', contact_phone: '+243810000000',
  owner: 'Lise T', number: 2, published_at: '2027-03-01T09:00', published_by: 'Bob T', stale: false, parts: [kitchen], draft: null, can_prepare: false, allergy_days: 30, billing: null,
}

test('une équipe lit sa partie, voit ce qui a changé et confirme sa lecture', async () => {
  const read = { ...sheet, parts: [{ ...kitchen, read: true, acks: [{ by: 'Awa T', at: '2027-03-02T10:00' }] }] }
  pointOfSale('/banquets/fiches/b1', ['event_sheet.view'], {
    'GET /api/v1/events/bookings/b1/sheet @e1': [200, sheet],
    'POST /api/v1/events/bookings/b1/sheet/steps @e1': [204, null],
    'POST /api/v1/events/bookings/b1/sheet/acknowledge @e1': [200, read],
  })
  expect(await screen.findByText('Arachides')).toBeTruthy()
  const heads = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)
  expect(heads[0]).toBe('Allergies')
  expect(screen.getAllByText('Modifié')).toHaveLength(1)
  expect(screen.getByText('80 × Menu').closest('s')).toBeTruthy()
  expect(screen.getByText('80 × Cocktail').closest('s')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Préparer/ })).toBeNull()
  fireEvent.click(screen.getByLabelText('10/03/2027 22:00 Envoi du dessert'))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/sheet/steps')[0][1]?.body))).toEqual({ key: 's1', done: true }))
  fireEvent.click(screen.getByRole('button', { name: 'J’ai lu la version 2' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/sheet/acknowledge')[0][1]?.body))).toEqual({ number: 2, team: 'cuisine' }))
})

test('la fiche demande du personnel, avec son équipe et ses heures', async () => {
  const draft = { number: 3, version: 1, teams: [], facts: [], items: [] }
  pointOfSale('/banquets/fiches/b1', ['event.view', 'event_sheet.view', 'event_sheet.edit'], {
    'GET /api/v1/events/bookings/b1/sheet @e1': [200, { ...sheet, can_prepare: true, draft }], 'PUT /api/v1/events/bookings/b1/sheet @e1': [200, sheet],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Demander du personnel' }))
  fill('Jusqu’à, personnel 1', '2027-03-10T23:00')
  fill('Nombre de personnes, personnel 1', '6')
  fill('Texte, personnel 1', 'Service')
  const team = screen.getByLabelText('Équipe, personnel 1') as HTMLSelectElement
  expect(team.required).toBe(true)
  fireEvent.change(team, { target: { value: 'salle' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer le brouillon' }))
  await waitFor(() => expect(lastBody('PUT', '/b1/sheet').items).toEqual([{ key: null, kind: 'personnel', team: 'salle', starts_at: '2027-03-10T18:00', ends_at: '2027-03-10T23:00', label: 'Service', guests: 6 }]))
})

test('le brouillon s’enregistre avant de se diffuser', async () => {
  const draft = { number: 3, version: 1, teams: ['salle'], facts: [{ team: 'cuisine', entries: [line({})] }], items: [{ key: 's1', kind: 'etape', team: '', starts_at: '2027-03-10T22:00', label: 'Fin', guests: null }] }
  const replies = pointOfSale('/banquets/fiches/b1', ['event.view', 'event_sheet.view', 'event_sheet.edit'], {
    'GET /api/v1/events/bookings/b1/sheet @e1': [200, { ...sheet, can_prepare: true }],
    'POST /api/v1/events/bookings/b1/sheet @e1': [201, sheet],
    'PUT /api/v1/events/bookings/b1/sheet @e1': [200, sheet],
    'POST /api/v1/events/bookings/b1/sheet/publish @e1': [200, sheet],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Préparer une nouvelle version' }))
  replies['GET /api/v1/events/bookings/b1/sheet @e1'] = [200, { ...sheet, can_prepare: true, draft }]
  const send = await screen.findByRole('button', { name: 'Diffuser la version 3' }) as HTMLButtonElement
  expect(send.disabled).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter une allergie' }))
  fill('Nombre de personnes, allergie 1', '3')
  fill('Texte, allergie 1', 'Arachides')
  expect(send.disabled).toBe(true)
  replies['GET /api/v1/events/bookings/b1/sheet @e1'] = [200, { ...sheet, can_prepare: true, draft: { ...draft, version: 2 } }]
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer le brouillon' }))
  const puts = () => vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url).endsWith('/sheet') && init?.method === 'PUT')
  await vi.waitFor(() => expect(puts()).toHaveLength(1))
  expect(JSON.parse(String(puts()[0][1]?.body))).toEqual({ version: 1, items: [
    { key: 's1', kind: 'etape', team: '', starts_at: '2027-03-10T22:00', ends_at: null, label: 'Fin', guests: null },
    { key: null, kind: 'allergie', team: '', starts_at: null, ends_at: null, label: 'Arachides', guests: 3 },
  ] })
  await vi.waitFor(() => expect((screen.getByRole('button', { name: 'Diffuser la version 3' }) as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(screen.getByRole('button', { name: 'Diffuser la version 3' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/sheet/publish')[0][1]?.body))).toEqual({ version: 2 }))
})

test('les fiches disent ce qui reste à lire et qui n’a pas confirmé', async () => {
  const row = { booking_id: 'b1', booking_number: 'EV-1', title: 'Mariage Kabeya', type: 'mariage', status: 'confirme', starts_on: '2027-03-10', ends_on: '2027-03-10', guests: 86, spaces: ['Salle Congo'], number: 2, has_draft: false, stale: true, waiting: ['cuisine', 'salle'], to_read: ['cuisine'] }
  pointOfSale('/banquets/fiches', ['event_sheet.view', 'event_sheet.edit'], { 'GET /api/v1/events/sheets @e1': [200, [row]] })
  expect((await screen.findByRole('link', { name: 'Mariage Kabeya' })).getAttribute('href')).toBe('/banquets/fiches/b1')
  expect(screen.getByText('À lire')).toBeTruthy()
  expect(screen.getByText('À remettre à jour')).toBeTruthy()
  expect(screen.getByText('Lecture attendue : Cuisine et bar, Salle et accueil.')).toBeTruthy()
})

test('le jour J se conduit sans voir un prix', async () => {
  const event = {
    id: 'b1', version: 4, number: 'EV-1', title: 'Mariage Kabeya', customer: 'Aline Kabeya', contact_name: '', contact_phone: '', status: 'confirme', starts_on: '2027-03-10', guaranteed: 86, present: null,
    needs_return: true, tab: { level: 'proche', open_orders: 0 }, returned: false, return_note: '', sheet_number: 2, stale: false, waiting: ['technique'], extras: [],
    slots: [{ id: 's1', space: 'Salle Congo', starts_at: '2027-03-10T18:00', ends_at: '2027-03-10T23:00', version: 7, over: false, next_at: null, threatened: false }],
    steps: [{ key: 'k1', team: 'salle', starts_at: '2027-03-10T17:00', label: 'Montage', late: true, done: null }],
  }
  const today = { day: '2027-03-10', today: '2027-03-10', now: '2027-03-10T17:30', events: [event], services: [{ id: 'v1', label: 'Boissons' }] }
  const replies = pointOfSale('/banquets/jour-j', ['event_sheet.view', 'event_sheet.execute'], {
    'GET /api/v1/events/today @e1': [200, today], 'POST /api/v1/events/bookings/b1/start @e1': [204, null], 'POST /api/v1/events/bookings/b1/extend @e1': [204, null],
    'POST /api/v1/events/bookings/b1/consumptions @e1': [204, null], 'POST /api/v1/events/bookings/b1/end @e1': [204, null],
  })
  expect(await screen.findByText('En retard')).toBeTruthy()
  expect(screen.getByText('Lecture attendue : Technique.')).toBeTruthy()
  const over = { ...event, status: 'en_cours', version: 5, slots: [{ ...event.slots[0], over: true, next_at: '2027-03-10T23:30', threatened: true }] }
  replies['GET /api/v1/events/today @e1'] = [200, { ...today, events: [over] }]
  fireEvent.click(screen.getByRole('button', { name: 'Commencer l’événement' }))
  expect(await screen.findByText(/il ne reste plus le temps de démonter/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Prolonger : Salle Congo' }))
  fill('Nouvelle fin', '2027-03-10T23:30')
  fireEvent.click(screen.getByRole('button', { name: 'Prolonger' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/extend')[0][1]?.body))).toEqual({ slot_id: 's1', version: 7, ends_at: '2027-03-10T23:30' }))
  fill('Prestation', 'v1')
  fill('Quantité', '2,5')
  fireEvent.click(screen.getByRole('button', { name: 'Noter' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/consumptions')[0][1]?.body))).toEqual({ service_id: 'v1', quantity: '2.5' }))
  fill('Personnes venues', '90')
  fireEvent.click(screen.getByLabelText('Tout le matériel est compté et rentré'))
  fill('Manquant ou abîmé', '2 chaises')
  fireEvent.click(screen.getByRole('button', { name: 'Terminer l’événement' }))
  await vi.waitFor(() => expect(JSON.parse(String(sentTo('/end')[0][1]?.body))).toEqual({ version: 5, present: 90, returned: true, return_note: '2 chaises' }))
  expect(screen.queryByText(/USD/)).toBeNull()
})

test('une équipe se compose en cochant les personnes', async () => {
  pointOfSale('/banquets/equipes', ['event_sheet.view', 'event_sheet.edit'], {
    'GET /api/v1/events/teams @e1': [200, { people: [{ id: 'u1', name: 'Awa T' }], teams: [{ team: 'cuisine', members: [{ id: 'u9', name: 'Partie T' }] }] }],
    'PUT /api/v1/events/teams @e1': [200, { people: [], teams: [] }],
  })
  fireEvent.click(await screen.findByLabelText('Awa T'))
  const puts = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'PUT')
  await vi.waitFor(() => expect(JSON.parse(String(puts()[0][1]?.body))).toEqual({ team: 'cuisine', user_ids: ['u9', 'u1'] }))
})

const lodgingLine = {
  id: 'll1', room_type_id: 'rt1', room_type: 'Double', plan_id: 'rp1', plan: 'Nuitée seule', arrival: '2027-03-10', departure: '2027-03-12', rooms: 15, adults: 2,
  price: '70.00', currency: 'USD', granted: 0, released: 0, reason: '',
}
const noLodging = {
  available: true, currency: 'USD', lodging: null, lines: [], quoted: [{ label: 'Chambre Double', quantity: '15' }], types: [{ id: 'rt1', name: 'Double', max_adults: 2 }],
  plans: [{ id: 'rp1', name: 'Nuitée seule' }], groups: [], situation: [], unnamed: 0,
}

test('un contingent de chambres se prépare avant la confirmation', async () => {
  const planned = { ...noLodging, lodging: { version: 1, status: 'prevu', billing: 'mixte', release_on: '2027-02-24', answer: '', asked_at: null }, lines: [lodgingLine] }
  const live = pointOfSale('/banquets/dossiers/b1/chambres', ['event.view', 'event.edit'], {
    'GET /api/v1/events/bookings/b1 @e1': [200, feast],
    'GET /api/v1/events/bookings/b1/lodging @e1': [200, noLodging],
    'PUT /api/v1/events/bookings/b1/lodging @e1': [200, planned],
  })
  expect(await screen.findByText('Hébergement au devis : 15 × Chambre Double.')).toBeTruthy()
  fill('Nombre de chambres', '15')
  fill('Départ', '2027-03-12')
  fill('Prix négocié par nuit et par chambre (USD)', '70,5')
  fill('Date de libération', '2027-02-24')
  fill('Facturation', 'mixte')
  live['GET /api/v1/events/bookings/b1/lodging @e1'] = [200, planned]
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  expect(await screen.findByText('La demande part d\'elle-même dès que l\'événement est confirmé.')).toBeTruthy()
  const put = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'PUT')
  expect(JSON.parse(String(put?.[1]?.body))).toEqual({
    version: null, billing: 'mixte', release_on: '2027-02-24',
    lines: [{ room_type_id: 'rt1', plan_id: 'rp1', arrival: '2027-03-10', departure: '2027-03-12', rooms: 15, adults: 2, price: '70.5' }],
  })
  expect(screen.queryByRole('button', { name: /Demander/ })).toBeNull()
})

test('ce que l’hôtel n’a pas accordé se voit et se redemande ; le reste se rend', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  const short = {
    ...noLodging, lodging: { version: 4, status: 'partiel', billing: 'responsable', release_on: '2027-02-24', answer: '', asked_at: '2027-01-05T10:00:00Z' },
    lines: [{ ...lodgingLine, granted: 12, released: 2, reason: '12 chambre(s) libre(s) pour 15 demandée(s) : il en manque le 11/03/2027.' }], groups: [{ id: 'g1', number: 'GRP-HTL-2027-0001', release_on: '2027-02-24' }],
    situation: [{ room_type: 'Double', arrival: '2027-03-10', departure: '2027-03-12', held: 12, named: 5, unnamed: 7, arrived: 0, freed: 0 }], unnamed: 7,
  }
  pointOfSale('/banquets/dossiers/b1/chambres', ['event.view', 'event.edit', 'reservation.view'], {
    'GET /api/v1/events/bookings/b1 @e1': [200, { ...feast, status: 'confirme' }],
    'GET /api/v1/events/bookings/b1/lodging @e1': [200, short],
    'POST /api/v1/events/bookings/b1/lodging/ask @e1': [200, short],
    'POST /api/v1/events/bookings/b1/lodging/release @e1': [200, short],
  })
  expect(await screen.findByText('12 chambres accordées sur 15')).toBeTruthy()
  expect(screen.getByText('Accordé en partie')).toBeTruthy()
  expect(screen.getByText('2 chambres rendues à la vente depuis')).toBeTruthy()
  expect(screen.getByText(/il en manque le 11\/03\/2027/)).toBeTruthy()
  expect(screen.getByRole('link', { name: 'GRP-HTL-2027-0001' }).getAttribute('href')).toContain('/groupes/g1')
  fireEvent.click(screen.getByRole('button', { name: 'Redemander les 3 chambres manquantes' }))
  await vi.waitFor(() => expect(sentTo('/lodging/ask')).toHaveLength(1))
  expect(JSON.parse(String(sentTo('/lodging/ask')[0][1]?.body))).toEqual({ version: 4 })
  const back = await screen.findByRole('button', { name: 'Rendre les 7 chambres sans nom' })
  await vi.waitFor(() => expect((back as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(back)
  await vi.waitFor(() => expect(sentTo('/lodging/release')).toHaveLength(1))
})

test("sans l'hébergement, les chambres restent sur le devis", async () => {
  pointOfSale('/banquets/dossiers/b1/chambres', ['event.view', 'event.edit'], {
    'GET /api/v1/events/bookings/b1 @e1': [200, feast],
    'GET /api/v1/events/bookings/b1/lodging @e1': [200, { ...noLodging, available: false, types: [], plans: [] }],
  })
  expect(await screen.findByText(/les chambres restent sur le devis seulement/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Enregistrer' })).toBeNull()
})

const partyTab = {
  active: true, editable: true, version: null, currency: 'USD', people: 80, limit: null, used: '0.00', left: null, level: 'libre', items: [], charges: [], open_orders: [],
}

test('la limite et le forfait de l’événement se règlent au dossier', async () => {
  const live = pointOfSale('/banquets/dossiers/b1/consommations', ['event.view', 'event.edit'], {
    'GET /api/v1/events/bookings/b1 @e1': [200, { ...feast, status: 'confirme' }],
    'GET /api/v1/events/bookings/b1/tab @e1': [200, partyTab],
    'GET /api/v1/events/tab-menu @e1': [200, [{ id: 'i1', name: 'Primus', category: 'Boissons', place: 'Bar' }]],
  })
  await screen.findByRole('option', { name: 'Primus · Boissons' })
  const saved = {
    ...partyTab, version: 1, limit: '300.00', used: '250.00', left: '50.00', level: 'proche',
    items: [{ item_id: 'i1', name: 'Primus', quantity: 2, per_person: true, planned: 160, used: 30, left: 130 }],
    charges: [{ id: 'c1', order_number: 7, outlet: 'Bar', on_date: '2027-03-10', total: '250.00', over: '0.00', agreed_name: '', cancelled: false, cancel_reason: '' }],
  }
  live['PUT /api/v1/events/bookings/b1/tab @e1'] = [200, saved]
  fill('Limite, taxes comprises (USD)', '300,00')
  fill('Ajouter un article de la carte', 'i1')
  fill('Quantité : Primus', '2')
  fireEvent.click(screen.getByLabelText('Par personne'))
  live['GET /api/v1/events/bookings/b1/tab @e1'] = [200, saved]
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  expect(await screen.findByText('Proche de la limite')).toBeTruthy()
  expect(screen.getByText(/30 servis sur 160/)).toBeTruthy()
  expect(screen.getByText(/Bar, commande n° 7/)).toBeTruthy()
  const put = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'PUT')
  expect(JSON.parse(String(put?.[1]?.body))).toEqual({ version: null, limit: '300.00', items: [{ item_id: 'i1', quantity: 2, per_person: true }] })
})

const servedEvent = { booking_id: 'b1', number: 'EV-1', title: 'Mariage Kabeya' }
const eventState = { ...servedEvent, open: true, currency: 'USD', limit: '30.00', used: '10.00', waiting: '25.00', left: '0.00', level: 'atteinte', items: [] }

test('une addition va au compte de l’événement, et la limite demande un accord', async () => {
  const plain = { ...fed, serves_events: true, event_id: null, event_number: '', event_title: '' }
  const linked = { ...plain, event_id: 'b1', event_number: 'EV-1', event_title: 'Mariage Kabeya' }
  const charged = { ...settledBill, invoice_number: null, payments: [], room_charge: null, event_charge: { event_number: 'EV-1', event_title: 'Mariage Kabeya', reversed_at: null, reversal_reason: '' } }
  const live = pointOfSale('/salle/c1', [...cashier, 'bill.charge_to_event'], {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, plain],
    'GET /api/v1/pos/events @e1': [200, [servedEvent]],
    'GET /api/v1/pos/orders/c1/event @e1': [200, eventState],
    'PUT /api/v1/pos/orders/c1/event @e1': [200, linked],
    'POST /api/v1/pos/orders/c1/bills @e1': [200, { ...linked, bills: [openPart], version: 4 }],
    'POST /api/v1/pos/bills/b1/charge-to-event @e1': [409, { code: 'LIMITE_ATTEINTE', message: 'La limite serait dépassée de 5.00 USD.', fields: {} }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Servir un événement' }))
  live['GET /api/v1/pos/orders/c1 @e1'] = [200, linked]
  fireEvent.click(await screen.findByRole('button', { name: /Mariage Kabeya/ }))
  expect(await screen.findByText(/Limite de .* atteinte/)).toBeTruthy()
  fireEvent.click(await screen.findByRole('button', { name: 'Au compte de l’événement' }))
  fireEvent.click(await screen.findByRole('button', { name: /^Mettre .* au compte$/ }))
  expect((await screen.findByRole('alert')).textContent).toContain('dépassée de 5.00 USD')
  live['POST /api/v1/pos/bills/b1/charge-to-event @e1'] = [200, charged]
  fireEvent.change(screen.getByLabelText('Nom de l’organisateur qui accepte'), { target: { value: 'Aline' } })
  fireEvent.click(screen.getByRole('button', { name: 'L’organisateur accepte' }))
  expect(await screen.findByRole('button', { name: 'Imprimer le bon' })).toBeTruthy()
  expect(JSON.parse(String(sentTo('/charge-to-event')[1][1]?.body))).toEqual({ agreed_name: 'Aline' })
})

test('sans événement à servir, rien ne s’ajoute à la commande', async () => {
  pointOfSale('/salle/c1', [...cashier, 'bill.charge_to_event'], {
    ...taking, 'GET /api/v1/pos/orders/c1 @e1': [200, { ...fed, serves_events: true, event_id: null }], 'GET /api/v1/pos/events @e1': [200, []],
  })
  await screen.findByRole('button', { name: 'Partager' })
  expect(screen.queryByRole('button', { name: 'Servir un événement' })).toBeNull()
})

const margin = { cost: '400.00', margin: '600.00', percent: '60.0', unknown: 2 }
const partyReview = {
  number: 'EV-1', title: 'Mariage', status: 'clos', currency: 'USD', guests_planned: 80, guaranteed: 85, present: 90, planned: '2700.00', real: '2950.00', planned_margin: margin, real_margin: margin,
  groups: [{ group: 'restauration', planned: '2000.00', real: '2250.00' }, { group: 'consommation', planned: '0.00', real: '21.55' }], included: [{ name: 'Primus', planned: 160, used: 120 }],
}

test('le bilan compare le devis au réel, la marge seulement avec son droit', async () => {
  const live = pointOfSale('/banquets/dossiers/b1/bilan', ['event.view', 'event.bill'], { 'GET /api/v1/events/bookings/b1/review @e1': [200, partyReview] })
  expect(await screen.findByText('Bar et restaurant')).toBeTruthy()
  expect(screen.getByText('60,0 %', { selector: 'td:last-child' })).toBeTruthy()
  expect(screen.getByText(/2 lignes n’ont pas de coût connu/)).toBeTruthy()
  cleanup()
  live['GET /api/v1/events/bookings/b1/review @e1'] = [200, { ...partyReview, planned_margin: null, real_margin: null }]
  pointOfSale('/banquets/dossiers/b1/bilan', ['event.view', 'event.bill'], live)
  expect(await screen.findByText('Bar et restaurant')).toBeTruthy()
  expect(screen.queryByText('Marge')).toBeNull()
})

test('les rapports des événements montrent occupation, conversion et chiffre', async () => {
  const counts = { asked: 4, sold: 1, lost: 1, cancelled: 0, open: 2, percent: 50 }
  const total = { events: 1, billed: 1, planned: '2700.00', invoiced: '2950.00', coming: '0.00', margin: null, unknown: 0 }
  pointOfSale('/banquets/rapports?start=2027-03-01&end=2027-03-31', ['event_report.view'], {
    'GET /api/v1/events/reports?start=2027-03-01&end=2027-03-31 @e1': [200, {
      start: '2027-03-01', end: '2027-03-31', days: 31, margins: false, spaces: [{ name: 'Salle A', events: 1, days: 3, hours: 15, percent: 10 }],
      conversion: { total: counts, types: [{ type: 'mariage', ...counts }], sources: [{ source: '', ...counts }], reasons: [{ reason: 'Trop cher', count: 1 }] },
      revenue: [{ currency: 'USD', penalties: '50.00', ...total, types: [{ type: 'mariage', ...total }] }],
      events: [{ id: 'b1', number: 'EV-1', title: 'Mariage Kabeya', type: 'mariage', status: 'clos', starts_on: '2027-03-10', guests: 90, currency: 'USD', planned: '2700.00', real: '2950.00', margin: null, percent: null, unknown: 0 }],
    }],
  })
  expect(await screen.findByText('Salle A')).toBeTruthy()
  expect(screen.getByText('Trop cher')).toBeTruthy()
  expect(screen.getByText('Mariage Kabeya')).toBeTruthy()
  expect(screen.getAllByText('50 %').length).toBeGreaterThan(1)
  expect(screen.getByText(/Pénalités d’annulation en plus/)).toBeTruthy()
  expect(screen.queryByText('Marge')).toBeNull()
})

const washed = (values: Record<string, number>) => ['propre', 'en_service', 'sale', 'en_lavage', 'en_reparation'].map((state) => ({ state, quantity: values[state] ?? 0 }))
const linenBoard = {
  types: [{ id: 'l1', name: 'Drap double', need: 24, total: 20, missing: 4, states: washed({ propre: 15, en_service: 5 }), waiting: 2, asked: [], linked: false, uniform: false }, { id: 'l2', name: 'Nappe', need: null, total: 0, missing: null, states: washed({}), waiting: 0, asked: [], linked: false, uniform: false }],
  places: [{ id: 'p1', name: 'Lingerie', state: 'propre', counting: false, lines: [{ linen_type_id: 'l1', quantity: 15 }] }, { id: 'p2', name: 'Chambres', state: 'en_service', counting: false, lines: [{ linen_type_id: 'l1', quantity: 5 }] }],
  late_batches: 0, to_claim: 0, losses: [] as object[], cleaning: { automatic: false, rooms: 0, problems: [] as object[] },
}
const linenOptions = { lodging: true, room_types: [{ id: 'rt1', name: 'Double', rooms: 4 }], sets: 3, approval_pieces: 0, currency: 'USD' }
const none = { count: 0, next: null, results: [] }
const torn = { id: 'd1', linen: 'Drap double', place: 'Lingerie', quantity: 2, cause: 'rebut', reason: 'Déchirés', status: 'a_approuver', requested_at: '2026-03-10T08:00:00Z', requested_by: 'Lino', decided_at: null, decided_by: null, refusal: '', mine: false }
const linenSupply = {
  stock: true, departments: [{ id: 'dep1', name: 'Hébergement' }],
  items: [
    { id: 'i1', name: 'Drap neuf', unit: 'piece', units: ['piece'], places: [{ warehouse_id: 'w1', name: 'Économat', quantity: '50' }] },
    { id: 'i2', name: 'Lessive', unit: 'kg', units: ['kg', 'g'], places: [{ warehouse_id: 'w1', name: 'Économat', quantity: '10' }] },
  ],
}
const linenReplies = {
  'GET /api/v1/laundry/balances @e1': [200, linenBoard], 'GET /api/v1/laundry/options @e1': [200, linenOptions],
  'GET /api/v1/laundry/supply @e1': [200, linenSupply], 'GET /api/v1/laundry/programs?archived=true @e1': [200, []],
  'GET /api/v1/laundry/discards?page=1&status=a_approuver @e1': [200, none], 'GET /api/v1/laundry/movements?page=1 @e1': [200, none],
} satisfies Record<string, Reply>

test('le tableau du linge montre le besoin, les états et les sorties à approuver', async () => {
  pointOfSale('/linge', ['linen.view'], { ...linenReplies, 'GET /api/v1/laundry/discards?status=a_approuver @e1': [200, { count: 1, next: null, results: [torn] }] })
  expect(await screen.findByText('Il manque 4 pièces')).toBeTruthy()
  expect(screen.getByText('Sans dotation')).toBeTruthy()
  expect(await screen.findByText(/1 sortie de linge attend un accord/)).toBeTruthy()
  expect(screen.queryByRole('link', { name: 'Déplacer du linge' })).toBeNull()
})

test('déplacer du linge : ce que le lieu contient, plusieurs types en un geste', async () => {
  pointOfSale('/linge/mouvements?geste=deplacer', ['linen.view', 'linen.move'], { ...linenReplies, 'POST /api/v1/laundry/movements @e1': [201, linenBoard] })
  const form = within(await screen.findByRole('form', { name: 'Déplacer du linge' }))
  fireEvent.change(form.getByLabelText('D’où'), { target: { value: 'p1' } })
  fireEvent.change(form.getByLabelText('Vers'), { target: { value: 'p2' } })
  fireEvent.click(form.getByRole('button', { name: 'Tout prendre : Drap double' }))
  expect(form.queryByText('Nappe')).toBeNull()
  fireEvent.click(form.getByRole('button', { name: 'Déplacer 15 pièces' }))
  expect((await screen.findByRole('status')).textContent).toBe('Enregistré.')
  expect(JSON.parse(String(sentTo('/laundry/movements').find((c) => c[1]?.method === 'POST')?.[1]?.body))).toMatchObject({ from_place_id: 'p1', to_place_id: 'p2', lines: [{ linen_type_id: 'l1', quantity: 15 }] })
})

test('une sortie de linge se demande, et une autre personne l’approuve', async () => {
  pointOfSale('/linge/mouvements?geste=sortir', ['linen.view', 'linen.move', 'linen.discard'], {
    ...linenReplies, 'POST /api/v1/laundry/discards @e1': [201, { ...torn, mine: true }],
    'GET /api/v1/laundry/discards?page=1&status=a_approuver @e1': [200, { count: 2, next: null, results: [torn, { ...torn, id: 'd2', linen: 'Nappe', mine: true }] }],
    'POST /api/v1/laundry/discards/d1/approve @e1': [200, { ...torn, status: 'sortie' }],
  })
  const form = within(await screen.findByRole('form', { name: 'Sortir du linge' }))
  fireEvent.change(form.getByLabelText('D’où'), { target: { value: 'p1' } })
  fireEvent.change(form.getByLabelText('Linge'), { target: { value: 'l1' } })
  fireEvent.change(form.getByLabelText('Pièces'), { target: { value: '2' } })
  fireEvent.change(form.getByLabelText('Motif'), { target: { value: 'Déchirés' } })
  fireEvent.click(await form.findByRole('button', { name: 'Demander la sortie' }))
  expect((await screen.findByRole('status')).textContent).toContain('Demande envoyée')
  fireEvent.click(await screen.findByRole('button', { name: 'Approuver la sortie : Drap double' }))
  await waitFor(() => expect(sentTo('/discards/d1/approve').length).toBe(1))
  expect(screen.queryByRole('button', { name: 'Approuver la sortie : Nappe' })).toBeNull()
})

const linenLine = { linen_type_id: 'l1', linen: 'Drap double', counted: null, counted_by: null, note: '', expected: null, gap: null, needs_reason: false, value: null }
const linenSheet = {
  id: 'c1', number: 1, status: 'ouvert', place: 'Lingerie', state: 'propre', opened_at: '2026-03-10T08:00:00Z', opened_by: 'Lino', submitted_at: null, submitted_by: null,
  closed_at: null, closed_by: null, reason: '', version: 1, lines: [linenLine], currency: 'USD', took_part: false,
}

test('le linge se compte à l’aveugle, puis l’écart s’explique et se valide', async () => {
  const live = pointOfSale('/linge/inventaires/c1', ['linen.view', 'linen.count', 'linen.approve_count'], {
    'GET /api/v1/laundry/counts/c1 @e1': [200, linenSheet], 'GET /api/v1/laundry/linen-types @e1': [200, []],
    'PUT /api/v1/laundry/counts/c1/lines @e1': [200, linenSheet], 'POST /api/v1/laundry/counts/c1/approve @e1': [200, linenSheet],
  })
  fireEvent.change(await screen.findByLabelText('Compté'), { target: { value: '12' } })
  const gap = { ...linenLine, counted: 12, counted_by: 'Lino', expected: 15, gap: -3, needs_reason: true, value: '-24.00' }
  live['GET /api/v1/laundry/counts/c1 @e1'] = [200, { ...linenSheet, status: 'a_valider', version: 2, lines: [gap] }]
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer Drap double' }))
  expect(await screen.findByText('Annoncé : 15 · compté : 12')).toBeTruthy()
  const put = vi.mocked(fetch).mock.calls.find(([url, init]) => String(url).endsWith('/counts/c1/lines') && init?.method === 'PUT')
  expect(JSON.parse(String(put?.[1]?.body))).toEqual({ lines: [{ linen_type_id: 'l1', counted: 12 }] })
  expect((screen.getByRole('button', { name: 'Valider les écarts' }) as HTMLButtonElement).disabled).toBe(true)
  live['GET /api/v1/laundry/counts/c1 @e1'] = [200, { ...linenSheet, status: 'a_valider', version: 2, lines: [{ ...gap, note: 'Volés', needs_reason: false }] }]
  fireEvent.change(screen.getByLabelText(/^Pourquoi cet écart/), { target: { value: 'Volés' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer Drap double' }))
  await waitFor(() => expect((screen.getByRole('button', { name: 'Valider les écarts' }) as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(screen.getByRole('button', { name: 'Valider les écarts' }))
  await waitFor(() => expect(sentTo('/counts/c1/approve').length).toBe(1))
})

test('qui a compté le linge ne valide pas l’écart', async () => {
  pointOfSale('/linge/inventaires/c1', ['linen.view', 'linen.count', 'linen.approve_count'], { 'GET /api/v1/laundry/counts/c1 @e1': [200, { ...linenSheet, status: 'a_valider', took_part: true }] })
  expect(await screen.findByText(/une autre personne doit le valider/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Valider les écarts' })).toBeNull()
})

test('un type de linge se crée avec sa dotation par type de chambre', async () => {
  pointOfSale('/reglages-linge', ['linen.view', 'laundry_config.manage'], {
    ...linenReplies, 'GET /api/v1/laundry/linen-types @e1': [200, []], 'GET /api/v1/laundry/places?archived=true @e1': [200, [{ id: 'p1', name: 'Lingerie', state: 'propre', provider_name: '', status: 'actif', version: 1 }]],
    'POST /api/v1/laundry/linen-types @e1': [201, {}],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Nouveau type de linge' }))
  fireEvent.change(screen.getByLabelText('Nom'), { target: { value: 'Drap' } })
  fireEvent.change(screen.getByLabelText('Coût de remplacement (USD)'), { target: { value: '12,5' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter une dotation' }))
  const row = within(screen.getByRole('group', { name: 'Dotation 1' }))
  fireEvent.change(row.getByLabelText('Pièces'), { target: { value: '2' } })
  fireEvent.change(row.getByLabelText('Par'), { target: { value: 'type_chambre' } })
  fireEvent.change(row.getByLabelText('Type de chambre'), { target: { value: 'rt1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Créer le type' }))
  await waitFor(() => expect(sentTo('/laundry/linen-types').some((c) => c[1]?.method === 'POST')).toBe(true))
  expect(JSON.parse(String(sentTo('/laundry/linen-types').find((c) => c[1]?.method === 'POST')?.[1]?.body))).toMatchObject({
    name: 'Drap', replacement_cost: '12.5', life_washes: null, allotments: [{ target: 'type_chambre', target_ref: 'rt1', units: null, quantity: 2, sets: null }],
  })
})

const plain = { provider_id: null, provider_name: '', provider_contact: '', price_basis: null, unit_price: null, status: 'actif', version: 1 }
const washPlaces = [
  { id: 'p1', name: 'Lingerie', state: 'propre', ...plain }, { id: 'p3', name: 'Local sale', state: 'sale', ...plain },
  { id: 'p4', name: 'Kivu', state: 'en_lavage', ...plain, provider_name: 'Kivu Clean', price_basis: 'kilo', unit_price: '1.5' }, { id: 'p5', name: 'Couture', state: 'en_reparation', ...plain },
]
const washLine = { id: 'w1', linen_type_id: 'l1', linen: 'Drap double', sent: 120, clean: null, rewash: null, damaged: null, missing: null, extra: 0, found: 0, lost: 0, waiting: 0, to_claim: 0 }
const wash = {
  id: 'b1', number: 'LV-1', status: 'envoye', carrier: 'Kivu Clean', pieces: 120, created_at: '2026-03-10T08:00:00Z', sent_at: '2026-03-10T09:00:00Z', due_at: '2026-03-11T09:00:00Z', received_at: null, late: true, to_claim: 0,
  from_place_id: 'p3', from_place: 'Local sale', to_place_id: 'p4', to_place: 'Kivu', outside: true, weight: '40.00', note: '', lines: [washLine], price_basis: 'kilo', unit_price: '1.5', expected_cost: '60.00', loss_cost: '0.00', currency: 'USD',
  invoice: null, created_by: 'Lino', sent_by: 'Lino', received_by: null, closed_at: null, closed_by: null, reason: '', obstacles: [], version: 2,
  program: '', cycles: null, products: [] as object[],
}
const washer = ['linen.view', 'linen.move', 'laundry_batch.manage']
const posted = (path: string) => JSON.parse(String(sentTo(path).find((c) => c[1]?.method === 'POST')?.[1]?.body))

test('un lot de lavage se prépare avec le linge sale présent', async () => {
  const board = { ...linenBoard, places: [...linenBoard.places, { id: 'p3', name: 'Local sale', state: 'sale', counting: false, lines: [{ linen_type_id: 'l1', quantity: 120 }] }] }
  pointOfSale('/linge/lots', washer, {
    ...linenReplies, 'GET /api/v1/laundry/balances @e1': [200, board], 'GET /api/v1/laundry/places @e1': [200, washPlaces],
    'GET /api/v1/laundry/batches?page=1&ongoing=true @e1': [200, { count: 1, next: null, results: [wash] }], 'POST /api/v1/laundry/batches @e1': [201, wash], 'GET /api/v1/laundry/batches/b1 @e1': [200, wash],
  })
  expect(await screen.findByText('En retard')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Nouveau lot' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Tout prendre : Drap double' }))
  expect(screen.getByText(/facture au kilo/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Poids (kg)'), { target: { value: '40,5' } })
  fireEvent.click(screen.getByRole('button', { name: 'Préparer le lot (120 pièces)' }))
  await waitFor(() => expect(sentTo('/laundry/batches').some((c) => c[1]?.method === 'POST')).toBe(true))
  expect(posted('/laundry/batches')).toMatchObject({ from_place_id: 'p3', to_place_id: 'p4', weight: '40.5', due_at: null, lines: [{ linen_type_id: 'l1', quantity: 120 }] })
})

test('le retour d’un lot calcule le manquant, puis la réponse du laveur se note', async () => {
  const live = pointOfSale('/linge/lots/b1', washer, {
    'GET /api/v1/laundry/batches/b1 @e1': [200, wash], 'GET /api/v1/laundry/places @e1': [200, washPlaces],
    'POST /api/v1/laundry/batches/b1/receive @e1': [200, wash], 'POST /api/v1/laundry/batches/b1/settle @e1': [200, wash],
  })
  const save = await screen.findByRole('button', { name: 'Enregistrer le retour' }) as HTMLButtonElement
  expect(save.disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('Propre : Drap double'), { target: { value: '122' } })
  expect(screen.getByText(/2 pièces en trop/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Propre : Drap double'), { target: { value: '115' } })
  fireEvent.change(screen.getByLabelText('Abîmé : Drap double'), { target: { value: '2' } })
  expect(screen.getByText('Il manque 3 pièces.')).toBeTruthy()
  await waitFor(() => expect(save.disabled).toBe(false))
  const back = { ...wash, status: 'recu', late: false, received_at: '2026-03-11T10:00:00Z', to_claim: 3, version: 3, lines: [{ ...washLine, clean: 115, rewash: 0, damaged: 2, missing: 3, to_claim: 3 }], obstacles: ['Drap double : 3 pièce(s) à réclamer'] }
  live['GET /api/v1/laundry/batches/b1 @e1'] = [200, back]
  fireEvent.click(save)
  fireEvent.change(await screen.findByLabelText('Réponse'), { target: { value: 'perdu' } })
  expect(posted('/batches/b1/receive')).toEqual({ version: 2, scrap_damaged: true, clean_place_id: 'p1', rewash_place_id: null, damaged_place_id: 'p5', lines: [{ line_id: 'w1', clean: 115, rewash: 0, damaged: 2, missing: 3, extra: 0 }] })
  expect(screen.queryByRole('button', { name: 'Clore le lot' })).toBeNull()
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'Égarés' } })
  live['GET /api/v1/laundry/batches/b1 @e1'] = [200, { ...back, to_claim: 0, obstacles: [], lines: [{ ...back.lines[0], to_claim: 0, lost: 3 }] }]
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  expect(await screen.findByRole('button', { name: 'Clore le lot' })).toBeTruthy()
  expect(posted('/batches/b1/settle')).toMatchObject({ line_id: 'w1', outcome: 'perdu', quantity: 3, reason: 'Égarés' })
})

test('le tableau du linge signale les retards et un taux de perte élevé', async () => {
  pointOfSale('/linge', ['linen.view'], {
    ...linenReplies, 'GET /api/v1/laundry/discards?status=a_approuver @e1': [200, none],
    'GET /api/v1/laundry/balances @e1': [200, { ...linenBoard, late_batches: 1, to_claim: 3, losses: [{ name: 'Kivu Clean', sent: 120, missing: 3, damaged: 2, percent: '2.5', high: true }] }],
  })
  expect(await screen.findByText(/1 lot de lavage est en retard. 3 pièces manquent/)).toBeTruthy()
  expect(screen.getByText('2,5 % perdu')).toBeTruthy()
  expect(screen.getByText('Taux élevé')).toBeTruthy()
})

test('la facture du prestataire se compare à ses lots clos', async () => {
  const billed = { id: 'b1', number: 'LV-1', sent_at: '2026-03-10T09:00:00Z', pieces: 120, weight: '40.00', expected: '60.00' }
  const bill = { id: 'f1', number: 'F-77', invoiced_on: '2026-03-31', amount: '65.00', batches: [] as object[], expected: null as string | null, gap: null as string | null }
  const live = pointOfSale('/linge/factures', ['linen.view', 'laundry_batch.bill'], {
    'GET /api/v1/laundry/batches/billing/providers @e1': [200, [{ id: 's1', name: 'Kivu Clean', waiting: 1 }]],
    'GET /api/v1/laundry/batches/billing?provider=s1 @e1': [200, { batches: [billed], invoices: [bill], currency: 'USD' }], 'POST /api/v1/laundry/batches/billing @e1': [200, {}],
  })
  fireEvent.click(await screen.findByLabelText('Lot LV-1'))
  fireEvent.change(screen.getByLabelText('Facture'), { target: { value: 'f1' } })
  live['GET /api/v1/laundry/batches/billing?provider=s1 @e1'] = [200, { batches: [], invoices: [{ ...bill, batches: [billed], expected: '60.00', gap: '5.00' }], currency: 'USD' }]
  fireEvent.click(screen.getByRole('button', { name: 'Rapprocher' }))
  expect(await screen.findByText(/de plus que prévu/)).toBeTruthy()
  expect(posted('/batches/billing')).toEqual({ provider_id: 's1', invoice_id: 'f1', batch_ids: ['b1'] })
})

test('le linge neuf sort du Stock, le linge déjà là n’en sort pas', async () => {
  const board = { ...linenBoard, types: linenBoard.types.map((row) => ({ ...row, linked: row.id === 'l1' })) }
  pointOfSale('/linge/mouvements?geste=entrer', ['linen.view', 'linen.move'], { ...linenReplies, 'GET /api/v1/laundry/balances @e1': [200, board], 'POST /api/v1/laundry/movements @e1': [201, board] })
  const quantity = await screen.findByLabelText(/Pièces.*Drap double/)
  expect((await screen.findByLabelText('Dépôt') as HTMLSelectElement).value).toBe('w1')
  expect(screen.queryByLabelText(/Pièces.*Nappe/)).toBeNull()
  fireEvent.change(quantity, { target: { value: '6' } })
  fireEvent.change(screen.getByLabelText('Rangé dans'), { target: { value: 'p1' } })
  fireEvent.submit(quantity.closest('form')!)
  await waitFor(() => expect(sentTo('/laundry/movements').some((c) => c[1]?.method === 'POST')).toBe(true))
  expect(posted('/laundry/movements')).toMatchObject({ warehouse_id: 'w1', lines: [{ linen_type_id: 'l1', quantity: 6 }] })
  cleanup()
  pointOfSale('/linge/mouvements?geste=entrer', ['linen.view', 'linen.move'], { ...linenReplies, 'GET /api/v1/laundry/balances @e1': [200, board] })
  fireEvent.click(await screen.findByLabelText('Déjà dans l’hôtel'))
  expect(screen.getByLabelText(/Pièces.*Nappe/)).toBeTruthy()
  expect(screen.queryByLabelText('Dépôt')).toBeNull()
})

test('le linge manquant se demande aux Achats, moins ce qui est déjà demandé', async () => {
  const board = { ...linenBoard, types: [{ ...linenBoard.types[0], asked: [{ number: 'DA-1', quantity: 1 }] }], cleaning: { automatic: true, rooms: 2, problems: [{ room: '101', problem: '1 × Drap double' }] } }
  pointOfSale('/linge', ['linen.view', 'linen.move'], {
    ...linenReplies, 'GET /api/v1/laundry/balances @e1': [200, board], 'GET /api/v1/laundry/discards?status=a_approuver @e1': [200, none], 'POST /api/v1/laundry/purchases @e1': [201, { number: 'DA-2' }],
  })
  expect(await screen.findByText('1 pièce demandée (DA-1)')).toBeTruthy()
  expect(screen.getByText('2 chambres servies.')).toBeTruthy()
  expect(screen.getByText('Chambre 101, il a manqué : 1 × Drap double')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Demander un achat' }))
  fireEvent.change(await screen.findByLabelText('Nécessaire le'), { target: { value: '2026-04-01' } })
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la demande' }))
  expect(await screen.findByText('Demande d’achat DA-2 envoyée.')).toBeTruthy()
  expect(posted('/laundry/purchases')).toMatchObject({ department_id: 'dep1', needed_on: '2026-04-01', lines: [{ linen_type_id: 'l1', quantity: 3 }] })
})

const cotton = { id: 'g1', name: 'Coton', basis: 'kilo', status: 'actif', version: 1, products: [{ id: 'q1', item_id: 'i2', name: 'Lessive', unit: 'g', dose: '20' }, { id: 'q2', item_id: null, name: 'Eau de javel', unit: 'cl', dose: '0.5' }] }

test('clore un lot lavé à l’hôtel : la dose prévue se corrige', async () => {
  const here = { ...wash, status: 'recu', outside: false, received_at: '2026-03-11T10:00:00Z', late: false, price_basis: null, unit_price: null, expected_cost: null }
  const live = pointOfSale('/linge/lots/b1', washer, {
    'GET /api/v1/laundry/batches/b1 @e1': [200, here], 'GET /api/v1/laundry/places @e1': [200, washPlaces], 'GET /api/v1/laundry/supply @e1': [200, linenSupply],
    'GET /api/v1/laundry/programs @e1': [200, [cotton]], 'POST /api/v1/laundry/batches/b1/close @e1': [200, here],
  })
  fireEvent.change(await screen.findByLabelText('Programme suivi'), { target: { value: 'g1' } })
  expect(screen.getByText('Dose prévue : 800 g')).toBeTruthy()
  const close = screen.getByRole('button', { name: 'Clore le lot' }) as HTMLButtonElement
  fireEvent.change(screen.getByLabelText('Quantité versée : Lessive'), { target: { value: '' } })
  await waitFor(() => expect(close.disabled).toBe(true))
  fireEvent.change(screen.getByLabelText('Quantité versée : Lessive'), { target: { value: '950,5' } })
  await waitFor(() => expect(close.disabled).toBe(false))
  live['GET /api/v1/laundry/batches/b1 @e1'] = [200, { ...here, status: 'clos', closed_at: '2026-03-11T11:00:00Z', closed_by: 'Lino', program: 'Coton', products: [{ name: 'Lessive', unit: 'g', planned: '800', used: '950.5', cost: '3.80', warehouse: 'Économat' }] }]
  fireEvent.click(close)
  expect(await screen.findByText(/Lessive : 950,5 g · prévu : 800/)).toBeTruthy()
  expect(posted('/batches/b1/close')).toEqual({ version: 2, program_id: 'g1', warehouse_id: 'w1', products: [{ product_id: 'q1', used: '950.5' }, { product_id: 'q2', used: '20' }] })
})

test('un programme de lavage se crée avec les articles du Stock', async () => {
  pointOfSale('/reglages-linge', ['linen.view', 'laundry_config.manage'], {
    ...linenReplies, 'GET /api/v1/laundry/linen-types @e1': [200, []], 'GET /api/v1/laundry/places?archived=true @e1': [200, []],
    'GET /api/v1/laundry/programs?archived=true @e1': [200, [cotton]], 'POST /api/v1/laundry/programs @e1': [201, cotton],
  })
  expect(await screen.findByText(/Lessive : 20 g par kilo · Eau de javel : 0,5 cl par kilo/)).toBeTruthy()
  fireEvent.click(await screen.findByRole('button', { name: 'Nouveau programme' }))
  const form = within(await screen.findByRole('form', { name: 'Nouveau programme' }))
  fireEvent.change(form.getByLabelText('Nom'), { target: { value: 'Délicat' } })
  fireEvent.change(form.getByLabelText('Article du Stock'), { target: { value: 'i2' } })
  fireEvent.change(form.getByLabelText('Dose par kilo'), { target: { value: '12,5' } })
  fireEvent.click(form.getByRole('button', { name: 'Créer le programme' }))
  await waitFor(() => expect(sentTo('/laundry/programs').some((c) => c[1]?.method === 'POST')).toBe(true))
  expect(posted('/laundry/programs')).toMatchObject({ name: 'Délicat', basis: 'kilo', products: [{ item_id: 'i2', unit: 'g', dose: '12.5' }] })
})

test('un uniforme se remet, s’échange, et un compte désactivé se voit', async () => {
  const issue = { id: 'u1', linen_type_id: 'l3', linen: 'Veste', place_id: 'p2', place: 'Chambres', member_id: 'm1', person: 'Lino Kasongo', left: true, quantity: 2, held: 2, returned: 0, lost: 0, signed: false, note: '', issued_at: '2026-03-10T08:00:00Z', issued_by: 'Grâce' }
  pointOfSale('/linge/uniformes', ['linen.view', 'linen.move'], {
    'GET /api/v1/laundry/balances @e1': [200, { ...linenBoard, types: [...linenBoard.types, { ...linenBoard.types[1], id: 'l3', name: 'Veste', uniform: true }] }],
    'GET /api/v1/laundry/uniforms?page=1 @e1': [200, { count: 1, next: null, results: [issue] }], 'GET /api/v1/laundry/uniforms/people @e1': [200, [{ id: 'm1', name: 'Lino Kasongo' }]],
    'GET /api/v1/laundry/places @e1': [200, [...washPlaces, { id: 'p2', name: 'Chambres', state: 'en_service', ...plain }]],
    'POST /api/v1/laundry/uniforms/u1/swap @e1': [200, issue], 'POST /api/v1/laundry/uniforms @e1': [201, issue],
  })
  expect(await screen.findByText('Compte désactivé')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Échanger l’uniforme de Lino Kasongo' }))
  const confirm = await screen.findByRole('button', { name: 'Confirmer l’échange' }) as HTMLButtonElement
  await waitFor(() => expect(confirm.disabled).toBe(false))
  fireEvent.click(confirm)
  await waitFor(() => expect(sentTo('/uniforms/u1/swap').length).toBe(1))
  expect(posted('/uniforms/u1/swap')).toMatchObject({ quantity: 2, dirty_place_id: 'p3', clean_place_id: 'p1' })
  fireEvent.click(screen.getByRole('button', { name: 'Remettre un uniforme' }))
  fireEvent.change(await screen.findByLabelText('Nom de la personne'), { target: { value: 'Jean' } })
  const give = screen.getByRole('button', { name: 'Confirmer la remise' }) as HTMLButtonElement
  expect(give.disabled).toBe(true)
  fireEvent.click(screen.getByLabelText('Le bon est signé sur papier'))
  await waitFor(() => expect(give.disabled).toBe(false))
  fireEvent.click(give)
  await waitFor(() => expect(sentTo('/laundry/uniforms').some((c) => c[1]?.body instanceof FormData)).toBe(true))
  const form = sentTo('/laundry/uniforms').find((c) => c[1]?.body instanceof FormData)![1]!.body as unknown as FormData
  expect(JSON.parse(String(form.get('data')))).toMatchObject({ linen_type_id: 'l3', from_place_id: 'p1', place_id: 'p2', quantity: 1, member_id: null, person_name: 'Jean', on_paper: true })
})

test('le rapport du linge compare les doses et dit ce que devient le linge', async () => {
  const now = new Date()
  const day = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
  pointOfSale('/linge/rapports', ['linen.view'], {
    [`GET /api/v1/laundry/report?start=${day}-01&end=${day}-${String(now.getDate()).padStart(2, '0')} @e1`]: [200, {
      currency: 'USD', without_program: 1,
      programs: [{ name: 'Coton', batches: 2, weight: '80', cycles: null, products: [{ name: 'Lessive', unit: 'g', planned: '1600', used: '2000', gap_percent: '25', per_kilo: '25', cost: '8.00' }] }],
      linen: [{ name: 'Drap double', entered: 20, left: [{ cause: 'vol', quantity: 2 }], gap: -1, cost: '24.00', washed: 120, total: 17, worn: '1.2' }],
    }],
  })
  expect(await screen.findByText('+25 %')).toBeTruthy()
  expect(screen.getByText(/1 lot lavé à l’hôtel a été clos sans programme/)).toBeTruthy()
  expect(screen.getByText('Vol : 2')).toBeTruthy()
})

const laundryOptions = { currency: 'USD', prices_include_tax: true, cutoff: '09:00', express_percent: 50, express_hours: 0, claim_cap: 0, stays: true, families: [{ code: 'services', name: 'Services' }] }
const shirt = { id: 'a1', name: 'Chemise', sales_family: 'services', status: 'actif', version: 1, prices: [{ service: 'lavage', price: '3.00', delay_hours: 8 }] }
const ticketRow = { id: 'k1', number: 'BL-2026-1', status: 'depose', room: '101', guest: 'Aline Kabeya', pieces: 2, express: false, promised_at: '2026-03-10T16:00:00Z', late: false, unclaimed: false, storage: '' }
const guestTicket = {
  ...ticketRow, stay_id: 's1', customer_id: 'c1', departure: '2026-03-12', after_departure: false, late_accepted: false, instructions: '', announced: 3, difference_answer: '', settlement: null, currency: 'USD', total: '6.00',
  invoice_id: null, invoice: null, due: null, leaving: null, leaving_note: '', withdrawn: [], claims: [] as object[], photos: [], created_at: '2026-03-10T08:00:00Z', created_by: 'Lino', confirmed_at: null, confirmed_by: null,
  ready_at: null, ready_by: null, closed_at: null, closed_by: null, handed_to: null, reason: '', version: 1,
  lines: [{ id: 'n1', article_id: 'a1', name: 'Chemise', service: 'lavage', quantity: 2, colour: 'Bleue', brand: '', condition: 'Col usé', unit_price: '3.00', total: '6.00' }],
}
const desk = ['laundry_ticket.view', 'laundry_ticket.create', 'laundry_ticket.hand_over']
const ticketReplies = { 'GET /api/v1/laundry/tickets/options @e1': [200, laundryOptions], 'GET /api/v1/laundry/articles @e1': [200, [shirt]] } satisfies Record<string, Reply>

test('recevoir le linge d’une chambre : prix et heure avant d’enregistrer', async () => {
  pointOfSale('/linge/tickets', desk, {
    ...ticketReplies, 'GET /api/v1/laundry/tickets?page=1&ongoing=true @e1': [200, none],
    'GET /api/v1/laundry/tickets/stays?q=101 @e1': [200, [{ stay_id: 's1', room: '101', names: 'Aline Kabeya', departure: '2026-03-12', refusal: 'PLAFOND_ATTEINT' }]],
    'POST /api/v1/laundry/tickets/preview @e1': [200, { currency: 'USD', total_ht: '5.17', total: '6.00', lines: [{ unit_price: '3.00', total: '6.00' }], promised_at: '2026-03-13T16:00:00Z', after_departure: true }],
    'POST /api/v1/laundry/tickets @e1': [201, guestTicket], 'GET /api/v1/laundry/tickets/k1 @e1': [200, guestTicket],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Recevoir du linge' }))
  const form = within(await screen.findByRole('form', { name: 'Recevoir du linge' }))
  fireEvent.change(await form.findByLabelText('Chambre ou nom'), { target: { value: '101' } })
  fireEvent.click(await form.findByRole('button', { name: /plafond atteint/ }))
  await form.findByRole('option', { name: /Chemise, lavage/ })
  fireEvent.change(form.getByLabelText('Ajouter un article'), { target: { value: 'a1 lavage' } })
  fireEvent.change(form.getByLabelText('Pièces'), { target: { value: '2' } })
  expect(await form.findByText(/2 pièces · 6,00/)).toBeTruthy()
  expect(form.getByText(/après le départ du client/)).toBeTruthy()
  fireEvent.click(form.getByRole('button', { name: 'Enregistrer le dépôt' }))
  expect(await screen.findByRole('form', { name: 'Confirmer avec le client' })).toBeTruthy()
  expect(posted('/laundry/tickets')).toMatchObject({ stay_id: 's1', customer_id: null, promised_at: null, announced: null, lines: [{ article_id: 'a1', service: 'lavage', quantity: 2 }] })
})

test('confirmer un ticket : un compte différent demande la réponse du client', async () => {
  pointOfSale('/linge/tickets/k1', desk, { 'GET /api/v1/laundry/tickets/k1 @e1': [200, guestTicket], 'POST /api/v1/laundry/tickets/k1/confirm @e1': [200, guestTicket] })
  const form = within(await screen.findByRole('form', { name: 'Confirmer avec le client' }))
  fireEvent.change(form.getByLabelText('Le client annonce 3, vous comptez 2 : sa réponse'), { target: { value: 'Deux, d’accord' } })
  fireEvent.click(form.getByRole('button', { name: /Confirmer pour/ }))
  await waitFor(() => expect(sentTo('/tickets/k1/confirm').length).toBe(1))
  expect(posted('/tickets/k1/confirm')).toMatchObject({ version: 1, settlement: 'chambre', difference_answer: 'Deux, d’accord', late_accepted: false })
})

test('un ticket impayé ne se rend pas sans motif, et une réclamation se décide à part', async () => {
  const claim = { id: 'r1', article: 'Chemise', kind: 'perte', quantity: 1, declaration: 'Introuvable', created_at: '2026-03-10T12:00:00Z', created_by: 'Lino', own: false, outcome: null, decision: '', amount: null, limit: '6.00', decided_at: null, decided_by: null }
  const ready = { ...guestTicket, status: 'pret', settlement: 'direct', invoice_id: 'f1', invoice: 'FA-1', due: '6.00' }
  pointOfSale('/linge/tickets/k1', desk, { 'GET /api/v1/laundry/tickets/k1 @e1': [200, ready] })
  expect(await screen.findByText(/Encaissez la facture avant/)).toBeTruthy()
  expect(screen.queryByLabelText('Motif pour rendre sans paiement')).toBeNull()
  cleanup()
  pointOfSale('/linge/tickets/k1', [...desk, 'laundry_ticket.adjust'], { 'GET /api/v1/laundry/tickets/k1 @e1': [200, { ...ready, status: 'en_litige', claims: [claim] }], 'POST /api/v1/laundry/tickets/claims/r1/decide @e1': [200, ready] })
  const form = within(await screen.findByRole('form', { name: 'Décider : Chemise' }))
  expect(screen.queryByRole('form', { name: 'Rendre le linge' })).toBeNull()
  fireEvent.change(form.getByLabelText('Décision'), { target: { value: 'reduction' } })
  fireEvent.change(form.getByLabelText(/^Réduction \(/), { target: { value: '2,5' } })
  fireEvent.change(form.getByLabelText('Explication'), { target: { value: 'Perdue' } })
  fireEvent.click(form.getByRole('button', { name: 'Décider' }))
  await waitFor(() => expect(sentTo('/claims/r1/decide').length).toBe(1))
  expect(posted('/claims/r1/decide')).toEqual({ outcome: 'reduction', decision: 'Perdue', amount: '2.5' })
})

test('le tarif du linge : un prix et un délai par service proposé', async () => {
  pointOfSale('/linge/tarif', ['laundry_ticket.view', 'laundry_config.manage'], { ...ticketReplies, 'POST /api/v1/laundry/articles @e1': [201, shirt] })
  expect(await screen.findByText(/lavage : 3,00.*en 8 heures/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Nouvel article' }))
  const form = within(screen.getByRole('form', { name: 'Nouvel article' }))
  fireEvent.change(form.getByLabelText('Nom'), { target: { value: 'Robe' } })
  fireEvent.change(form.getByLabelText(/Famille de vente/), { target: { value: 'services' } })
  const dry = within(form.getByRole('group', { name: 'nettoyage à sec' }))
  fireEvent.change(dry.getByLabelText('Prix (USD)'), { target: { value: '11,60' } })
  fireEvent.change(dry.getByLabelText('Délai (heures)'), { target: { value: '24' } })
  fireEvent.click(form.getByRole('button', { name: 'Créer l’article' }))
  await waitFor(() => expect(sentTo('/laundry/articles').some((c) => c[1]?.method === 'POST')).toBe(true))
  expect(posted('/laundry/articles')).toEqual({ name: 'Robe', sales_family: 'services', prices: [{ service: 'nettoyage_sec', price: '11.60', delay_hours: 24 }] })
})

// Ressources humaines.

const hrOptions = {
  whole: true, establishments: [{ id: 'e1', name: 'Hôtel du Lac' }], positions: [{ id: 'f1', name: 'Femme de chambre' }],
  departments: [{ id: 's1', name: 'Étages', establishment_id: 'e1' }, { id: 's2', name: 'Cuisine', establishment_id: 'e1' }],
}
const floorsJob = { establishment: 'Hôtel du Lac', department: 'Étages', position: 'Femme de chambre', starts_on: '2026-01-01', ends_on: null }
const marie = { id: 'm1', number: 'S00001', first_name: 'Marie', last_name: 'Ilunga', phone: '+243812345678', status: 'actif', has_photo: false, place: floorsJob }
const marieFile = { ...marie, version: 1, whole: true, account: null, assignments: [{ ...floorsJob, id: 'a1', department_id: 's1', position_id: 'f1', is_main: true, version: 1 }] }
const hrReplies: Record<string, Reply> = {
  'GET /api/v1/hr/options @e1': [200, hrOptions],
  'GET /api/v1/hr/employees?status=actif&page=1 @e1': [200, { count: 1, next: null, results: [marie] }],
  'GET /api/v1/hr/employees/m1 @e1': [200, marieFile],
  'GET /api/v1/hr/employees/m1/documents @e1': [200, { categories: [], documents: [] }],
  'GET /api/v1/hr/employees/m1/contracts @e1': [200, []],
}
const lastBody = (method: string, end: string) => JSON.parse(String(vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url).endsWith(end) && init?.method === method).at(-1)?.[1]?.body))

test('l’annuaire montre poste, service et téléphone, et se filtre par service', async () => {
  pointOfSale('/salaries', ['employee.view', 'employee.view_all'], {
    ...hrReplies, 'GET /api/v1/hr/employees?department=s2&status=actif&page=1 @e1': [200, { count: 0, next: null, results: [] }],
  })
  expect((await screen.findByRole('link', { name: 'Marie Ilunga' })).getAttribute('href')).toBe('/salaries/m1')
  expect(screen.getByText('Femme de chambre · Étages')).toBeTruthy()
  expect(screen.getByRole('link', { name: '+243812345678' })).toBeTruthy()
  expect(screen.queryByRole('link', { name: 'Nouveau salarié' })).toBeNull()
  fireEvent.change(screen.getByLabelText('Service'), { target: { value: 's2' } })
  expect(await screen.findByText('Personne ne correspond à cette recherche.')).toBeTruthy()
})

test('un chef sans service comprend pourquoi son annuaire est vide', async () => {
  pointOfSale('/salaries', ['employee.view'], {
    'GET /api/v1/hr/options @e1': [200, { ...hrOptions, whole: false, departments: [] }],
    'GET /api/v1/hr/employees?status=actif&page=1 @e1': [200, { count: 0, next: null, results: [] }],
  })
  expect(await screen.findByText(/Vous ne dirigez aucun service/)).toBeTruthy()
})

test('un homonyme est montré avant de créer un second dossier', async () => {
  const live = pointOfSale('/salaries/nouveau', ['employee.view', 'employee.create'], {
    ...hrReplies, 'POST /api/v1/hr/employees @e1': [409, { code: 'DOUBLON_PROBABLE', message: 'x', candidates: [{ id: 'm1', number: 'S00001', name: 'Marie Ilunga', archived: true, same_birth_date: true, visible: true }] }],
  })
  await screen.findByLabelText('Prénom')
  const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
  fill('Prénom', 'Marie'); fill('Nom', 'Ilunga'); fill('Service', 's1'); fill('Fonction', 'f1'); fill('Premier jour', '2026-02-01')
  fireEvent.click(screen.getByRole('button', { name: 'Créer le dossier' }))
  expect(await screen.findByText('même nom, même date de naissance')).toBeTruthy()
  live['POST /api/v1/hr/employees @e1'] = [201, marieFile]
  fireEvent.click(screen.getByRole('button', { name: 'C’est une autre personne : créer' }))
  expect(await screen.findByRole('heading', { name: 'Marie Ilunga' })).toBeTruthy()
  expect(lastBody('POST', '/hr/employees')).toMatchObject({ force: true, assignment: { department_id: 's1', position_id: 'f1', starts_on: '2026-02-01', ends_on: null } })
})

test('les données privées restent masquées jusqu’au geste, puis se modifient', async () => {
  const kept = { version: 2, birth_date: '1990-05-01', address: '12 avenue du Lac', dependants: [{ name: 'Louis', relation: 'fils', birth_date: null }] }
  pointOfSale('/salaries/m1', ['employee.view', 'employee.view_all', 'employee.edit', 'employee.view_private'], {
    ...hrReplies, 'GET /api/v1/hr/employees/m1/private @e1': [200, kept], 'PUT /api/v1/hr/employees/m1/private @e1': [200, { ...kept, version: 3, address: 'Rue 5' }],
  })
  const show = await screen.findByRole('button', { name: 'Afficher les données privées' })
  const reads = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith('/private')).length
  expect(reads()).toBe(0)
  fireEvent.click(show)
  expect(await screen.findByText('12 avenue du Lac')).toBeTruthy()
  expect(reads()).toBe(1)
  const section = screen.getByRole('heading', { name: 'Données privées' }).closest('section')!
  fireEvent.click(within(section).getByRole('button', { name: 'Modifier' }))
  fireEvent.change(screen.getByLabelText('Adresse'), { target: { value: 'Rue 5' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  expect(await screen.findByText('Rue 5')).toBeTruthy()
  expect(lastBody('PUT', '/private')).toMatchObject({ version: 2, address: 'Rue 5', dependants: [{ name: 'Louis', birth_date: null }] })
  fireEvent.click(screen.getByRole('button', { name: 'Masquer' }))
  expect(screen.queryByText('Rue 5')).toBeNull()
})

test('un compte de paiement mobile se propose, et une autre personne l’accorde', async () => {
  const row = { id: 'b1', kind: 'mobile', hint: '5678', status: 'en_attente', proposed_by: 'Rita', created_at: '2026-03-10T08:00:00Z', decided_by: '', decided_at: null, mine: true, readable: false, decidable: false }
  const live = pointOfSale('/salaries/m1', ['employee.view', 'employee.view_all', 'employee.edit_bank'], {
    ...hrReplies, 'GET /api/v1/hr/employees/m1/bank-accounts @e1': [200, { told: false, accounts: [] }], 'POST /api/v1/hr/employees/m1/bank-accounts @e1': [201, { told: false, accounts: [row] }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Proposer un compte' }))
  expect(screen.getByText(/personne d’autre ne le préviendra/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Moyen de paiement'), { target: { value: 'mobile' } })
  fireEvent.change(screen.getByLabelText('Opérateur'), { target: { value: 'Opérateur A' } })
  fireEvent.change(screen.getByLabelText('Numéro de téléphone du compte'), { target: { value: '0812345678' } })
  live['GET /api/v1/hr/employees/m1/bank-accounts @e1'] = [200, { told: false, accounts: [row] }]
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer pour accord' }))
  expect(await screen.findByText('Une autre personne doit donner son accord.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Donner mon accord' })).toBeNull()
  expect(lastBody('POST', '/bank-accounts')).toEqual({ kind: 'mobile', holder: 'Marie Ilunga', institution: 'Opérateur A', account: '0812345678' })
})

test('un service se crée avec son chef, qui doit avoir un compte pour voir son équipe', async () => {
  pointOfSale('/reglages-rh', ['hr_config.manage'], {
    'GET /api/v1/hr/departments @e1': [200, [{ id: 's1', name: 'Étages', manager_id: 'm1', manager: 'Marie Ilunga', manager_has_account: false, status: 'actif', version: 1 }]],
    'GET /api/v1/hr/managers @e1': [200, [{ id: 'm1', name: 'Marie Ilunga (S00001)' }]], 'GET /api/v1/hr/positions @e1': [200, []],
    'POST /api/v1/hr/departments @e1': [201, {}], 'GET /api/v1/hr/social-profile @e1': [200, { country: 'CD', legal_entities: [], rules: [] }], 'GET /api/v1/hr/templates @e1': [200, []], 'GET /api/v1/hr/absence-types @e1': [200, { types: [], proposals: [], holidays: [] }], 'GET /api/v1/hr/clock-terminals @e1': [200, []],
  })
  expect(await screen.findByText('Sans compte : ne voit pas son équipe')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Nouveau service' }))
  fireEvent.change(screen.getByLabelText('Nom'), { target: { value: 'Salle' } })
  fireEvent.change(screen.getByLabelText('Chef de service (facultatif)'), { target: { value: 'm1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(lastBody('POST', '/hr/departments')).toEqual({ name: 'Salle', manager_id: 'm1' }))
})

// Contrats de travail.

const firstTerms = { id: 'v1', number: 1, effective_on: '2026-01-01', position_id: 'f1', position: 'Femme de chambre', category: '', weekly_hours: '45.00', weekly_days: null, has_salary: true, reason: '', signed_on: null, signed_by: '', has_file: false, version: 1 }
const draftContract = {
  id: 'c1', employee_id: 'm1', employee: 'Marie Ilunga', legal_entity_id: 'l1', legal_entity: 'Lac SARL', country: 'CD', kind: 'duree_determinee', reason: 'Saison', position: 'Femme de chambre',
  starts_on: '2026-01-01', ends_on: '2028-06-30', trial_length: null, trial_unit: 'mois', trial_ends_on: null, family_separated: false, needs_permit: false, renews_id: null, parallel: false, status: 'preparation',
  signed_on: null, ended_on: null, end_reason: '', override_codes: [], override_reason: '', current_version_id: 'v1', versions: [firstTerms], suspensions: [], version: 1,
}
const contractRights = ['employee.view', 'employee.view_all', 'employment_contract.view', 'employment_contract.create', 'employment_contract.sign', 'employment_contract.terminate', 'employment_contract.view_salary']

test('un contrat se prépare avec sa durée du travail et son salaire', async () => {
  pointOfSale('/salaries/m1/contrat', contractRights, {
    ...hrReplies, 'GET /api/v1/hr/contract-options @e1': [200, { legal_entities: [{ id: 'l1', name: 'Lac SARL', currency: 'USD' }], currencies: ['CDF', 'USD'] }],
    'POST /api/v1/hr/employees/m1/contracts @e1': [201, draftContract], 'GET /api/v1/hr/contracts/c1 @e1': [200, draftContract],
  })
  const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
  await screen.findByLabelText('Société employeur')
  await screen.findByRole('option', { name: 'Femme de chambre' })
  expect(screen.queryByLabelText('Terme (dernier jour)')).toBeNull()
  fill('Type de contrat', 'duree_determinee')
  fill('Premier jour', '2026-01-01'); fill('Terme (dernier jour)', '2028-06-30'); fill('Motif du contrat', 'Saison')
  fill('Fonction', 'f1'); fill('Durée du travail', '37,5'); fill('Salaire de base (facultatif)', '1 450,50')
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer la préparation' }))
  await waitFor(() => expect(lastBody('POST', '/hr/employees/m1/contracts')).toMatchObject({
    kind: 'duree_determinee', ends_on: '2028-06-30', weekly_hours: '37.5', weekly_days: null, salary: { amount: '1450.50', currency: 'USD', frequency: 'mois' }, legal_entity_id: 'l1',
  }))
})

test('un contrôle demande un motif, un autre interdit de signer', async () => {
  const path = `GET /api/v1/hr/contracts/c1/check?signed_on=${new Date().toLocaleDateString('sv')} @e1`
  const long = { code: 'DUREE_CONTRAT_DEPASSEE', message: 'La durée dépasse le maximum de 24 mois.', blocking: false }
  const replies = { ...hrReplies, 'GET /api/v1/hr/contracts/c1 @e1': [200, draftContract] as Reply }
  pointOfSale('/contrats-travail/c1', contractRights, { ...replies, [path]: [200, [long]], 'POST /api/v1/hr/contracts/c1/sign @e1': [200, draftContract] })
  expect(await screen.findByText('La durée dépasse le maximum de 24 mois.')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Motif pour signer malgré ces points'), { target: { value: 'Avis du conseil' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer la signature' }))
  await waitFor(() => expect(sentTo('/hr/contracts/c1/sign')).toHaveLength(1))
  const form = sentTo('/hr/contracts/c1/sign')[0][1]?.body as FormData
  expect([form.get('override_reason'), form.get('version'), form.has('file')]).toEqual(['Avis du conseil', '1', false])
  cleanup()
  pointOfSale('/contrats-travail/c1', contractRights, { ...replies, [path]: [200, [{ code: 'AGE_MINIMAL', message: 'Trop jeune.', blocking: true }]] })
  expect(await screen.findByText('Trop jeune.')).toBeTruthy()
  expect((screen.getByRole('button', { name: 'Enregistrer la signature' }) as HTMLButtonElement).disabled).toBe(true)
})

test('le salaire d’un contrat signé reste masqué jusqu’au geste', async () => {
  const signed = { ...draftContract, status: 'actif', signed_on: '2026-01-01', versions: [{ ...firstTerms, signed_on: '2026-01-01', signed_by: 'Rita' }] }
  pointOfSale('/contrats-travail/c1', contractRights, {
    ...hrReplies, 'GET /api/v1/hr/contracts/c1 @e1': [200, signed], 'POST /api/v1/hr/contract-versions/v1/salary @e1': [200, { salary: { amount: '450.00', currency: 'USD', frequency: 'mois' } }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Afficher (noté au journal)' }))
  expect(await screen.findByText(/450,00 USD par mois/)).toBeTruthy()
  expect(screen.getByText('Version signée à joindre')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Modifier' })).toBeNull()
})

test('les échéances séparent ce qui arrive de ce qui manque', async () => {
  const row = { object_id: 'c1', employee_id: 'm1', employee: 'Marie Ilunga', contract_id: 'c1', category: '' }
  pointOfSale('/echeances-rh', contractRights, { 'GET /api/v1/hr/deadlines @e1': [200, [{ ...row, kind: 'terme', due_on: '2026-03-01', days: 5 }, { ...row, kind: 'sans_contrat', contract_id: null, due_on: null, days: null }]] })
  expect(await screen.findByText('dans 5 jours')).toBeTruthy()
  expect(screen.getAllByRole('link', { name: 'Marie Ilunga' }).map((a) => a.getAttribute('href'))).toEqual(['/contrats-travail/c1', '/salaries/m1'])
})

test('une règle sociale proposée ne vaut qu’après validation', async () => {
  const profile = { country: 'CD', legal_entities: [], rules: [{ code: 'fixed_term_max_months', theme: 'contrats', minimum: 0, maximum: 120, proposal: { value: 24, source: 'Mémoire' }, rows: [] }] }
  pointOfSale('/reglages-rh', ['employee.view', 'hr_config.manage'], {
    'GET /api/v1/hr/departments @e1': [200, []], 'GET /api/v1/hr/managers @e1': [200, []], 'GET /api/v1/hr/positions @e1': [200, []], 'GET /api/v1/hr/templates @e1': [200, []], 'GET /api/v1/hr/absence-types @e1': [200, { types: [], proposals: [], holidays: [] }], 'GET /api/v1/hr/clock-terminals @e1': [200, []],
    'GET /api/v1/hr/social-profile @e1': [200, profile], 'POST /api/v1/hr/social-profile @e1': [201, profile],
  })
  expect(await screen.findByText('Aucune règle validée')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /^Valider une règle/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Je valide cette règle' }))
  await waitFor(() => expect(lastBody('POST', '/hr/social-profile')).toMatchObject({ code: 'fixed_term_max_months', value: 24, source: 'Mémoire', legal_entity_id: null }))
})

const morning = { id: 'h1', establishment_id: 'e1', name: 'Matin', letter: 'M', segments: [{ starts: '07:00', ends: '15:00', break_minutes: 30 }], status: 'actif', version: 1 }
const shiftOptions = { departments: [{ id: 's1', name: 'Étages', establishment_id: 'e1', establishment: 'Hôtel du Lac', can_plan: true }], positions: hrOptions.positions, patterns: [morning] }
const draftVersion = { id: 'v2', number: 2, status: 'brouillon', published_at: null, published_by: '', override_reason: '', version: 4 }
const mariesShift = { id: 'q1', employee_id: 'm1', position_id: 'f1', position: 'Femme de chambre', day: '2026-01-05', starts: '07:00', ends: '15:00', break_minutes: 30, minutes: 450, letter: 'M', waits_agreement: false }
const planningBoard = {
  department_id: 's1', department: 'Étages', establishment: 'Hôtel du Lac', week: '2026-01-05', can_plan: true, can_publish: true, shown: draftVersion, versions: [draftVersion],
  people: [{ id: 'm1', name: 'Marie Ilunga', position_id: 'f1', position: 'Femme de chambre', department: '', away: ['2026-01-07'], minutes: 450 }],
  others: [], shifts: [mariesShift], unseen: [{ employee: 'Paul Kabila', has_account: false }],
  needs: [{ id: 'b1', day: '2026-01-05', starts: '07:00', ends: '15:00', position_id: null, position: '', required: 2, covered: 1, source: '', suggested: null }],
}
const boardPath = 'GET /api/v1/hr/schedules?department=s1&week=2026-01-05 @e1'
const planningReplies = (issues: object[], canOverride = true): Record<string, Reply> => ({
  'GET /api/v1/hr/shift-options @e1': [200, shiftOptions], 'GET /api/v1/hr/loans @e1': [200, []], 'GET /api/v1/hr/shift-swaps @e1': [200, { waiting: [], recent: [] }], [boardPath]: [200, planningBoard],
  'GET /api/v1/hr/schedules/v2/check @e1': [200, { issues, can_override: canOverride }],
})
const planner = ['shift.view', 'shift.plan', 'shift.publish']
const shortRest = { code: 'REPOS_INSUFFISANT', level: 'alerte', message: 'Marie Ilunga : 9 h de repos au lieu de 11 h le 2026-01-05.', employee_id: 'm1', day: '2026-01-05' }

test('planning : un horaire choisi se pose d’un clic, une absence reste sans motif', async () => {
  pointOfSale('/planning-equipe?semaine=2026-01-07', planner, { ...planningReplies([]), 'POST /api/v1/hr/schedules/v2/shifts @e1': [201, planningBoard] })
  const table = within(await screen.findByRole('table'))
  expect(table.getByRole('button', { name: /07:00–15:00/ })).toBeTruthy()
  expect(table.getByText('Absent')).toBeTruthy()
  expect(table.getByText('1 sur 2, incomplet')).toBeTruthy()
  expect(screen.getByText(/à prévenir de vive voix/)).toBeTruthy()
  expect(table.queryByRole('button', { name: 'Ajouter un créneau : Marie Ilunga, mercredi 07/01/2026' })).toBeNull()
  fireEvent.change(screen.getByLabelText('Horaire à poser'), { target: { value: 'h1' } })
  fireEvent.click(table.getByRole('button', { name: 'Ajouter un créneau : Marie Ilunga, mardi 06/01/2026' }))
  await waitFor(() => expect(sentTo('/schedules/v2/shifts').length).toBe(1))
  expect(posted('/schedules/v2/shifts')).toEqual({ employee_id: 'm1', position_id: 'f1', day: '2026-01-06', pattern_id: 'h1' })
})

test('planning : une alerte demande un motif, un blocage empêche de publier', async () => {
  pointOfSale('/planning-equipe?semaine=2026-01-05', planner, { ...planningReplies([shortRest]), 'POST /api/v1/hr/schedules/v2/publish @e1': [200, planningBoard] })
  fireEvent.change(await screen.findByLabelText('Motif pour publier malgré les alertes'), { target: { value: 'Remplacement' } })
  expect(screen.getByText(/9 h de repos au lieu de 11 h le 05\/01\/2026/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Publier le planning' }))
  await waitFor(() => expect(sentTo('/schedules/v2/publish').length).toBe(1))
  expect(posted('/schedules/v2/publish')).toEqual({ version: 4, override_reason: 'Remplacement' })
  cleanup()
  pointOfSale('/planning-equipe?semaine=2026-01-05', planner, planningReplies([{ ...shortRest, level: 'blocage' }]))
  expect(await screen.findByText(/avant de publier/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Publier le planning' })).toBeNull()
  cleanup()
  pointOfSale('/planning-equipe?semaine=2026-01-05', planner, planningReplies([shortRest], false))
  expect(await screen.findByText(/un droit que vous n’avez pas/)).toBeTruthy()
})

test('les besoins s’enregistrent pour toute la semaine en une fois', async () => {
  pointOfSale('/planning-equipe?semaine=2026-01-05', planner, { ...planningReplies([]), 'PUT /api/v1/hr/staffing-needs @e1': [204, null] })
  fireEvent.click(await screen.findByRole('button', { name: 'Besoins' }))
  const form = within(screen.getByRole('region', { name: 'Besoins' }))
  fireEvent.change(form.getByLabelText('Personnes'), { target: { value: '3' } })
  fireEvent.click(form.getByRole('button', { name: 'Enregistrer pour toute la semaine' }))
  expect(await form.findByText('Besoins enregistrés.')).toBeTruthy()
  const body = lastBody('PUT', '/hr/staffing-needs')
  expect(body.days).toHaveLength(7)
  expect(body.needs).toEqual([{ starts: '07:00', ends: '15:00', position_id: null, required: 3 }])
})

test('planning publié : il se lit sans se modifier', async () => {
  const shown = { ...draftVersion, status: 'publie', published_at: '2026-01-02T10:00:00Z', published_by: 'Chloé' }
  pointOfSale('/planning-equipe?semaine=2026-01-05', ['shift.view'], {
    ...planningReplies([]), 'GET /api/v1/hr/shift-options @e1': [200, { ...shiftOptions, departments: [{ ...shiftOptions.departments[0], can_plan: false }] }],
    [boardPath]: [200, { ...planningBoard, can_plan: false, can_publish: false, shown, versions: [shown], unseen: [] }],
  })
  const table = within(await screen.findByRole('table'))
  expect(table.queryAllByRole('button')).toHaveLength(0)
  expect(screen.queryByRole('button', { name: 'Préparer une modification' })).toBeNull()
  expect(screen.queryByText('Contrôles')).toBeNull()
})

test('un horaire coupé se crée en deux parties', async () => {
  pointOfSale('/horaires-types', planner, { 'GET /api/v1/hr/shift-patterns @e1': [200, [morning]], 'POST /api/v1/hr/shift-patterns @e1': [201, morning] })
  expect(await screen.findByText(/07:00–15:00 \(30 min de pause\)/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Nouvel horaire type' }))
  const form = within(screen.getByRole('form', { name: 'Nouvel horaire type' }))
  fireEvent.click(form.getByRole('button', { name: 'Ajouter une coupure' }))
  fireEvent.change(form.getByLabelText('Nom'), { target: { value: 'Coupure' } })
  fireEvent.change(form.getByLabelText('Lettre affichée au planning'), { target: { value: 'C' } })
  ;['11:00', '18:00'].forEach((value, i) => fireEvent.change(form.getAllByLabelText('Début')[i], { target: { value } }))
  ;['15:00', '22:00'].forEach((value, i) => fireEvent.change(form.getAllByLabelText('Fin')[i], { target: { value } }))
  fireEvent.click(form.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(sentTo('/hr/shift-patterns').some((c) => c[1]?.method === 'POST')).toBe(true))
  expect(posted('/hr/shift-patterns')).toEqual({ name: 'Coupure', letter: 'C', segments: [{ starts: '11:00', ends: '15:00', break_minutes: 0 }, { starts: '18:00', ends: '22:00', break_minutes: 0 }] })
})

const balance = (available: string, waiting = '0.00') => ({ counter: 'conge_annuel', earned: '13.00', taken: '5.00', waiting, available })
const ownLeave = { linked: true, today: '2026-01-05', can_delegate: false, balances: [balance('8.00')], types: [{ id: 'a1', name: 'Congé annuel', counter: 'conge_annuel', proof: 'aucun', max_days: null }, { id: 'a2', name: 'Maladie ou accident', counter: '', proof: 'certificat', max_days: null }], requests: [] }
const askedLeave = {
  id: 'd1', employee_id: 'm1', employee: 'Marie Ilunga', department: 'Étages', type: 'Congé annuel', counter: 'conge_annuel', starts_on: '2026-01-12', ends_on: '2026-01-16', days: '5.0', status: 'soumise', needs_second: false,
  first_by: '', answered_by: '', answer: '', offered_starts_on: null, offered_ends_on: null, proof: '', proof_on: null, cancel_asked: false, can_answer: true, can_cancel: true, version: 1,
}
const leaveBoard = { month: '2026-01-01', today: '2026-01-05', can_close: false, waiting: [askedLeave], rows: [], holidays: [], closed: [], departments: [{ id: 's1', name: 'Étages' }], types: [], people: [] }
const leavePath = 'GET /api/v1/hr/leave-requests?month=2026-01-01 @e1'

test('mon espace : ses créneaux, un changement tardif à confirmer, le salaire masqué', async () => {
  const me = {
    name: 'Marie Ilunga', number: 'S00001', phone: '', place: floorsJob, today: '2026-01-05', coming: [{ ...mariesShift, department: 'Étages', establishment: 'Hôtel du Lac' }],
    to_confirm: [{ id: 'n1', department: 'Étages', week: '2026-01-05' }], documents: [], bank: [], certificates: [], items: [], tips: [], tasks: [],
    contracts: [{ id: 'c1', legal_entity: 'Lac SARL', kind: 'duree_indeterminee', position: 'Femme de chambre', starts_on: '2026-01-01', ends_on: null, status: 'actif', signed_on: '2026-01-01', ended_on: null, end_reason: '', versions: [{ id: 't1', number: 1, effective_on: '2026-01-01', position: 'Femme de chambre', has_salary: true, has_file: false }] }],
  }
  const replies: Record<string, Reply> = {
    'GET /api/v1/hr/me': [200, { employee: me }],
    'GET /api/v1/hr/me/week?week=2026-01-05': [200, { week: '2026-01-05', shifts: [{ ...mariesShift, department: 'Étages', establishment: 'Hôtel du Lac' }], teams: [{ department: 'Étages', establishment: 'Hôtel du Lac', people: [{ name: 'Paul Kabila', shifts: [{ day: '2026-01-06', starts: '08:00', ends: '16:00', letter: 'J' }] }] }] }],
    'GET /api/v1/hr/me/leave': [200, ownLeave], 'GET /api/v1/hr/me/swaps': [200, []], 'GET /api/v1/hr/me/timesheets?week=2026-01-05': [200, { week: '2026-01-05', code: 'choisi', rows: [], hours: null, rates: hourRates }],
    'POST /api/v1/hr/me/notices/n1/seen': [204, null], 'POST /api/v1/hr/me/terms/t1/salary': [200, { salary: { amount: '450.00', currency: 'USD', frequency: 'mois' } }],
  }
  pointOfSale('/mon-espace', [], replies)
  expect(await screen.findByText('lundi 05/01/2026')).toBeTruthy()
  expect(await screen.findByText('1 créneau, 7 h 30 de travail prévu.')).toBeTruthy()
  expect(screen.getByText('Paul Kabila')).toBeTruthy()
  expect(screen.queryByText(/450/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Afficher mon salaire' }))
  expect(await screen.findByText(/450,00.*par mois/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'J’ai vu mon planning' }))
  await waitFor(() => expect(sentTo('/notices/n1/seen').length).toBe(1))
  cleanup()
  pointOfSale('/mon-espace', [], { 'GET /api/v1/hr/me': [200, { employee: null }] })
  expect(await screen.findByText(/n’est lié à aucun dossier/)).toBeTruthy()
})

test('mon espace : la demande montre les jours décomptés et le solde avant l’envoi', async () => {
  const me = { name: 'Marie Ilunga', number: 'S00001', phone: '', place: null, today: '2026-01-05', coming: [], to_confirm: [], documents: [], bank: [], certificates: [], items: [], tips: [], tasks: [], contracts: [] }
  const replies: Record<string, Reply> = {
    'GET /api/v1/hr/me': [200, { employee: me }], 'GET /api/v1/hr/me/week?week=2026-01-05': [200, { week: '2026-01-05', shifts: [], teams: [] }], 'GET /api/v1/hr/me/leave': [200, ownLeave], 'GET /api/v1/hr/me/swaps': [200, []], 'GET /api/v1/hr/me/timesheets?week=2026-01-05': [200, { week: '2026-01-05', code: 'choisi', rows: [], hours: null, rates: hourRates }],
    'POST /api/v1/hr/me/leave/preview': [200, { days: '9.0', available: '8.00', left: '-1.00', code: 'SOLDE_INSUFFISANT', message: 'Le solde disponible ne suffit pas.' }],
    'POST /api/v1/hr/me/leave': [201, { ...askedLeave }],
  }
  const live = pointOfSale('/mon-espace', [], replies)
  fireEvent.click(await screen.findByRole('button', { name: 'Demander une absence' }))
  fireEvent.change(screen.getByLabelText('Type d’absence'), { target: { value: 'a1' } })
  fireEvent.change(screen.getByLabelText('Premier jour'), { target: { value: '2026-01-12' } })
  expect(await screen.findByText('Le solde disponible ne suffit pas.')).toBeTruthy()
  const send = screen.getByRole('button', { name: 'Envoyer la demande' }) as HTMLButtonElement
  expect(send.disabled).toBe(true)
  live['POST /api/v1/hr/me/leave/preview'] = [200, { days: '5.0', available: '8.00', left: '3.00', code: '', message: '' }]
  fireEvent.change(screen.getByLabelText('Dernier jour (compris)'), { target: { value: '2026-01-16' } })
  expect(await screen.findByText(/Il vous reste 8 : après cette absence, 3\./)).toBeTruthy()
  fireEvent.click(send)
  await waitFor(() => expect(sentTo('/hr/me/leave').some((c) => c[1]?.method === 'POST' && String(c[0]).endsWith('/leave'))).toBe(true))
  // Une maladie rappelle de ne pas écrire de diagnostic.
  fireEvent.click(await screen.findByRole('button', { name: 'Demander une absence' }))
  fireEvent.change(screen.getByLabelText('Type d’absence'), { target: { value: 'a2' } })
  expect(screen.getByText(/N’écrivez jamais le diagnostic/)).toBeTruthy()
})

test('absences : le chef voit l’entourage de la demande, accepte, ou refuse avec un motif', async () => {
  const sick = { ...askedLeave, id: 'd2', employee: 'Paul Kabila', type: '', counter: '', can_answer: false, can_cancel: false }
  pointOfSale('/absences?mois=2026-01', ['leave_request.approve'], {
    [leavePath]: [200, { ...leaveBoard, waiting: [askedLeave, sick] }],
    'GET /api/v1/hr/leave-requests/d1 @e1': [200, { ...askedLeave, balance: balance('3.00', '5.00'), absent: [{ employee: 'Jean Mwamba', starts_on: '2026-01-14', ends_on: '2026-01-15' }], shifts: 4, uncovered: 1 }],
    'POST /api/v1/hr/leave-requests/d1/approve @e1': [200, askedLeave], 'POST /api/v1/hr/leave-requests/d1/refuse @e1': [200, askedLeave],
  })
  expect(await screen.findByText('À traiter (2)')).toBeTruthy()
  expect(screen.getByText('Paul Kabila').closest('p')?.textContent).toContain('Absent')
  expect(screen.queryByRole('button', { name: 'Accepter la demande de Paul Kabila' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Détail de l’absence de Marie Ilunga' }))
  expect(await screen.findByText(/Jean Mwamba \(14\/01\/2026 – 15\/01\/2026\)/)).toBeTruthy()
  expect(screen.getByText('4 créneaux publiés seront à pourvoir.')).toBeTruthy()
  expect(screen.getByText('1 besoin du planning ne sera pas couvert.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Fermer une période' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Refuser la demande de Marie Ilunga' }))
  fireEvent.change(screen.getByLabelText('Motif, lu par la personne'), { target: { value: 'Groupe attendu' } })
  fireEvent.click(screen.getByRole('button', { name: 'Refuser' }))
  await waitFor(() => expect(lastBody('POST', '/refuse')).toEqual({ version: 1, reason: 'Groupe attendu' }))
  fireEvent.click(screen.getByRole('button', { name: 'Accepter la demande de Marie Ilunga' }))
  await waitFor(() => expect(lastBody('POST', '/approve')).toEqual({ version: 1 }))
})

test('absences : le calendrier marque les jours sans motif, une période se ferme', async () => {
  pointOfSale('/absences?mois=2026-01', ['leave_request.approve', 'employee.view_all'], {
    [leavePath]: [200, { ...leaveBoard, can_close: true, waiting: [], rows: [{ ...askedLeave, status: 'approuvee', type: '' }], holidays: [{ id: 'h1', establishment_id: null, day: '2026-01-04', name: 'Martyrs' }] }],
    'POST /api/v1/hr/closed-periods @e1': [201, {}],
  })
  const row = (await screen.findByRole('rowheader', { name: 'Marie Ilunga' })).closest('tr')!
  expect(row.querySelectorAll('abbr')).toHaveLength(5)
  expect(screen.getByText(/04\/01\/2026 \(Martyrs\)/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Fermer une période' }))
  fireEvent.change(screen.getByLabelText('Motif (par exemple : haute saison)'), { target: { value: 'Fêtes' } })
  fireEvent.change(screen.getByLabelText('Premier jour'), { target: { value: '2026-12-20' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(lastBody('POST', '/hr/closed-periods')).toEqual({ reason: 'Fêtes', department_id: null, starts_on: '2026-12-20', ends_on: null, max_absent: 0 }))
})

test('compteurs : une reprise ouvre le compteur, le solde se lit ligne par ligne', async () => {
  const list = { ready: false, today: '2026-01-05', rows: [{ id: 'm1', number: 'S00001', name: 'Marie Ilunga', balances: [balance('8.00'), { ...balance('0.00'), counter: 'recuperation', earned: '0.00', taken: '0.00' }] }] }
  const live = {
    'GET /api/v1/hr/leave-balances @e1': [200, list], 'GET /api/v1/hr/leave-balances/m1?counter=conge_annuel @e1': [200, [{ id: 'x1', kind: 'reprise', effective_on: '2026-01-01', days: '4.50', balance: '4.50', reason: 'Registre', by: 'Rita T' }]],
    'GET /api/v1/hr/leave-balances/m1?counter=recuperation @e1': [200, []], 'POST /api/v1/hr/leave-movements @e1': [201, []],
  } as Record<string, Reply>
  pointOfSale('/compteurs-conges', ['leave_balance.adjust'], live)
  expect(await screen.findByText(/les congés ne s’acquièrent pas encore/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Mouvements de Marie Ilunga' }))
  expect(await screen.findByText('+4,5')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Compteur'), { target: { value: 'recuperation' } })
  fireEvent.click(await screen.findByRole('button', { name: 'Reprendre un solde' }))
  fireEvent.change(screen.getByLabelText('Jours restants à la reprise'), { target: { value: '2,5' } })
  fireEvent.change(screen.getByLabelText(/Origine ou motif/), { target: { value: 'Registre 2025' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(lastBody('POST', '/hr/leave-movements')).toEqual({ employee_id: 'm1', counter: 'recuperation', kind: 'reprise', days: '2.5', effective_on: '2026-01-05', reason: 'Registre 2025' }))
})

const clockPlace = { name: 'Entrée du personnel', establishment: 'Hôtel du Lac', timezone: 'Africa/Kinshasa', now: '2026-01-05T07:00:00Z', public_key: '' }
const clockPerson = { must_choose: false, name: 'Marie Ilunga', photo: '', state: 'dehors', since: null, options: ['arrivee'], ticket: 'jeton' }

function typeCode(number: string, code: string) {
  for (const digit of number) fireEvent.click(screen.getByRole('button', { name: digit }))
  fireEvent.click(screen.getByRole('button', { name: 'Suivant' }))
  for (const digit of code) fireEvent.click(screen.getByRole('button', { name: digit }))
  fireEvent.click(screen.getByRole('button', { name: 'Entrer' }))
}

test('pointage : la tablette s’associe sans session, puis montre le nom, le bouton attendu et l’heure', async () => {
  localStorage.clear()
  open('/pointage', {
    'POST /api/v1/hr/clock/pair': [200, { ...clockPlace, key: 'clé' }],
    'GET /api/v1/hr/clock?pending=0': [200, clockPlace],
    'POST /api/v1/hr/clock/person': [200, clockPerson],
    'POST /api/v1/hr/clock/entries': [200, { name: 'Marie Ilunga', kind: 'arrivee', at: '2026-01-05T06:58:00Z' }],
  })
  fireEvent.change(await screen.findByLabelText('Code d’association'), { target: { value: 'abcd-2345' } })
  fireEvent.click(screen.getByRole('button', { name: 'Associer cette tablette' }))
  expect(await screen.findByText('Hôtel du Lac')).toBeTruthy()
  typeCode('2', '2580')
  expect(await screen.findByRole('heading', { name: 'Marie Ilunga' })).toBeTruthy()
  expect(lastBody('POST', '/clock/person')).toEqual({ number: '2', code: '2580' })
  expect(screen.queryByRole('button', { name: 'Je pars' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'J’arrive' }))
  expect(await screen.findByText('07:58')).toBeTruthy()
  expect(lastBody('POST', '/clock/entries')).toMatchObject({ ticket: 'jeton', kind: 'arrivee' })
  fireEvent.click(screen.getByRole('button', { name: 'Personne suivante' }))
  expect((screen.getByLabelText('Matricule') as HTMLInputElement).value).toBe('')
  localStorage.clear()
})

test('pointage : un code faux se dit sans nommer personne, un code provisoire se remplace', async () => {
  localStorage.setItem('nodinno.clock.key', 'clé')
  localStorage.setItem('nodinno.clock.place', JSON.stringify(clockPlace))
  const replies: Record<string, Reply> = {
    'GET /api/v1/hr/clock?pending=0': [200, clockPlace],
    'POST /api/v1/hr/clock/person': [409, { code: 'MATRICULE_OU_CODE', message: 'Matricule ou code incorrect.' }],
    'POST /api/v1/hr/clock/code': [204, null],
  }
  open('/pointage', replies)
  await screen.findByLabelText('Matricule')
  typeCode('2', '9999')
  expect(await screen.findByText('Matricule ou code incorrect.')).toBeTruthy()
  replies['POST /api/v1/hr/clock/person'] = [200, { ...clockPerson, must_choose: true }]
  typeCode('2', '482915')
  fireEvent.change(await screen.findByLabelText('Nouveau code (4 à 8 chiffres)'), { target: { value: '2580' } })
  fireEvent.change(screen.getByLabelText('Le même code, une seconde fois'), { target: { value: '2581' } })
  fireEvent.click(screen.getByRole('button', { name: 'Garder ce code' }))
  expect(await screen.findByText('Les deux codes sont différents.')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Le même code, une seconde fois'), { target: { value: '2580' } })
  fireEvent.click(screen.getByRole('button', { name: 'Garder ce code' }))
  expect(await screen.findByRole('button', { name: 'J’arrive' })).toBeTruthy()
  expect(lastBody('POST', '/clock/code')).toEqual({ number: '2', code: '482915', new_code: '2580' })
  localStorage.clear()
})

const dayRow = {
  employee_id: 'p1', employee: 'Marie Ilunga', number: 'S00001', department_id: 'd1', department: 'Étages', day: '2026-01-05', status: 'ouverte', over: true, away: false,
  shifts: [{ starts: '08:00', ends: '16:00', break_minutes: 0 }], entries: [{ id: 'n1', kind: 'arrivee', at: '2026-01-05T07:00:00Z', time: '08:00', next_day: false, method: 'terminal', offline: false, drift_minutes: 0, establishment: '', reason: '', author: '', replaced: false }],
  planned: 480, worked: 480, rest: 0, late: 0, left: 0, early: 0, extra: 0, early_ok: null, extra_ok: null, break_minutes: null, note: '', codes: [] as string[], undecided: false,
  validated_by: '', dispute_round: 0, dispute_note: '', answer: '', answered_by: '', own: false,
}

const hourRates = { first: 30, second: 60, rest: 100, holiday: null, night: 25 }
const noMinutes = { normal: 0, first: 0, second: 0, rest: 0, holiday: 0, unsorted: 0, night: 0 }
const restDay = { department_id: 'd1', department: 'Étages', day: '2026-01-11', minutes: { ...noMinutes, rest: 240 }, rest_day: true, rest_said: null, rest_note: '', holiday: '', refused: 30, note: 'Non demandé' }
const classed = {
  employee_id: 'p1', employee: 'Marie Ilunga', number: 'S00001', totals: { ...noMinutes, normal: 2700, first: 360, second: 120, rest: 240, holiday: 60 }, days: [restDay],
  refused: 30, waiting: 1, outdated: 0, rules_needed: ['holiday_rate'], over_week: true, over_year: false, own: false,
}

test('heures classées : les tranches se lisent avec leur taux, le jour de repos se corrige avec un motif', async () => {
  const week = { week: '2026-01-05', today: '2026-01-12', department_id: 'd1', departments: [{ id: 'd1', name: 'Étages' }] }
  pointOfSale('/feuilles-de-temps', ['timesheet.validate'], {
    'GET /api/v1/hr/timesheets @e1': [200, { ...week, can_correct: false, tolerance: 5, rows: [] }],
    'GET /api/v1/hr/timesheets/hours @e1': [200, { ...week, rates: hourRates, people: [classed, { ...classed, employee_id: 'p4', employee: 'Chloé Mbuyi', own: true }] }],
    'POST /api/v1/hr/timesheets/rest-day @e1': [204, null],
  })
  const line = await screen.findByRole('row', { name: /^Marie Ilunga/ })
  expect(line.textContent).toContain('Plafond de la semaine atteint')
  expect(within(line).getAllByRole('cell').slice(0, 5).map((c) => c.textContent)).toEqual(['45 h 00', '6 h 00', '2 h 00', '4 h 00', '1 h 00'])
  expect(screen.getByRole('columnheader', { name: /^Jour férié/ }).textContent).toContain('taux à valider')
  expect(screen.getByRole('note').textContent).toContain('Jour férié travaillé')
  fireEvent.click(screen.getByRole('button', { name: 'Détail des heures : Chloé Mbuyi' }))
  expect(screen.queryByRole('button', { name: /jour de repos/ })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Détail des heures : Marie Ilunga' }))
  expect(screen.getByText(/Faites, non accordées : 30 min/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /^Pas un jour de repos :/ }))
  fireEvent.change(screen.getByLabelText('Motif, lu par la personne'), { target: { value: 'Échangé' } })
  fireEvent.click(screen.getByRole('button', { name: 'Pas un jour de repos' }))
  await waitFor(() => expect(lastBody('POST', '/timesheets/rest-day')).toEqual({ employee_id: 'p1', department_id: 'd1', day: '2026-01-11', value: false, note: 'Échangé' }))
})

test('feuilles de temps : sans écart, un seul geste ; un dépassement attend une réponse', async () => {
  const over = { ...dayRow, employee_id: 'p2', employee: 'Paul Kabeya', extra: 75, codes: ['DEPASSEMENT'], undecided: true }
  const missing = { ...dayRow, employee_id: 'p3', employee: 'Luc Mbala', worked: 0, codes: ['DEPART_MANQUANT'] }
  const own = { ...dayRow, employee_id: 'p4', employee: 'Chloé Mbuyi', own: true }
  pointOfSale('/feuilles-de-temps', ['timesheet.validate', 'time_entry.create_manual'], {
    'GET /api/v1/hr/timesheets @e1': [200, { week: '2026-01-05', today: '2026-01-07', department_id: 'd1', departments: [{ id: 'd1', name: 'Étages' }], can_correct: true, tolerance: 5, rows: [dayRow, over, missing, own] }],
    'GET /api/v1/hr/timesheets/hours @e1': [200, { week: '2026-01-05', today: '2026-01-07', department_id: 'd1', departments: [], rates: hourRates, people: [] }],
    'POST /api/v1/hr/timesheets/validate @e1': [200, { count: 1 }], 'POST /api/v1/hr/timesheets/decide @e1': [200, over], 'POST /api/v1/hr/time-entries @e1': [200, missing],
  })
  expect(await screen.findByText('À regarder (2)')).toBeTruthy()
  expect(screen.getByText('Dépassement 1 h 15')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /^Valider : Luc Mbala/ })).toBeNull()
  // Ses propres heures ne partent jamais avec les autres.
  fireEvent.click(screen.getByRole('button', { name: 'Valider cette journée' }))
  await waitFor(() => expect(lastBody('POST', '/timesheets/validate')).toEqual({ rows: [{ employee_id: 'p1', department_id: 'd1', day: '2026-01-05', worked: 480 }] }))
  fireEvent.click(screen.getByRole('button', { name: 'Ne pas compter 1 h 15' }))
  fireEvent.change(screen.getByLabelText('Motif, lu par la personne'), { target: { value: 'Non demandé' } })
  fireEvent.click(screen.getAllByRole('button', { name: 'Ne pas compter 1 h 15' })[1])
  await waitFor(() => expect(lastBody('POST', '/timesheets/decide')).toMatchObject({ employee_id: 'p2', extra_ok: false, early_ok: null, note: 'Non demandé' }))
  fireEvent.click(screen.getByRole('button', { name: /^Corriger un pointage : Luc Mbala/ }))
  fireEvent.change(await screen.findByLabelText('Heure'), { target: { value: '16:00' } })
  fireEvent.change(screen.getAllByLabelText('Motif, lu par la personne').at(-1)!, { target: { value: 'Oubli' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(lastBody('POST', '/time-entries')).toEqual({ employee_id: 'p3', department_id: 'd1', day: '2026-01-05', reason: 'Oubli', replaces_id: null, kind: 'depart', time: '16:00', next_day: false }))
})

test('présences du jour : les retards se lisent avec le téléphone à appeler', async () => {
  const person = { employee_id: 'p1', employee: 'Marie Ilunga', phone: '+243 1', state: 'en_retard', shifts: [{ starts: '08:00', ends: '16:00', break_minutes: 0 }], arrived: null, left: null, late: 20 }
  pointOfSale('/presences', ['timesheet.validate'], {
    'GET /api/v1/hr/attendance/today @e1': [200, { day: '2026-01-05', now: '08:20', clocking: false, departments: [{ id: 'd1', name: 'Étages', people: [person] }] }],
  })
  expect(await screen.findByText('20 min de retard')).toBeTruthy()
  expect(screen.getByRole('link', { name: '+243 1' })).toBeTruthy()
  expect(screen.getByText(/Aucune tablette de pointage en service/)).toBeTruthy()
})

test('mon espace : une journée validée se conteste, le code se change avec le mot de passe', async () => {
  const me = { name: 'Marie Ilunga', number: 'S00001', phone: '', place: null, today: '2026-01-07', coming: [], to_confirm: [], documents: [], bank: [], certificates: [], items: [], tips: [], tasks: [], contracts: [] }
  pointOfSale('/mon-espace', [], {
    'GET /api/v1/hr/me': [200, { employee: me }], 'GET /api/v1/hr/me/week?week=2026-01-05': [200, { week: '2026-01-05', shifts: [], teams: [] }], 'GET /api/v1/hr/me/leave': [200, ownLeave], 'GET /api/v1/hr/me/swaps': [200, []],
    'GET /api/v1/hr/me/timesheets?week=2026-01-05': [200, { week: '2026-01-05', code: 'aucun', rows: [{ ...dayRow, status: 'validee', validated_by: 'Chloé Mbuyi' }], hours: classed, rates: hourRates }],
    'POST /api/v1/hr/me/timesheets/dispute': [204, null], 'POST /api/v1/hr/me/clock-code': [204, null],
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Détail : lundi/ }))
  expect(screen.getByText('Jour de repos (+100 %)').nextSibling?.textContent).toBe('4 h 00')
  fireEvent.click(screen.getByRole('button', { name: 'Contester cette journée' }))
  fireEvent.change(screen.getByLabelText('Qu’est-ce qui ne va pas ?'), { target: { value: 'Partie à 17 h' } })
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }))
  await waitFor(() => expect(lastBody('POST', '/dispute')).toEqual({ department_id: 'd1', day: '2026-01-05', note: 'Partie à 17 h' }))
  fireEvent.click(screen.getByRole('button', { name: 'Choisir mon code de pointage' }))
  expect(screen.getByLabelText('Votre mot de passe, pour confirmer')).toBeTruthy()
})

// Paie.

const payPeriod = { id: 'pp1', number: 1, starts_on: '2026-06-01', ends_on: '2026-06-30', status: 'en_controle', version: 2, closed_by: '', closed_at: null }
const payLines = [{ element: 'heures_normales', label: 'Heures normales', unit: 'minutes', currency: '', total: '-60.00', previous: '10800.00', late: true }, { element: 'rubrique_r1', label: 'Prime de service', unit: 'montant', currency: 'USD', total: '50.00', previous: '0.00', late: false }]
const payDetail = {
  period: payPeriod, today: '2026-07-02', waivers: [], alerts: [{ code: 'SANS_CODE', employee: '', detail: 'Prime de service' }], rules_needed: false, exports: [], can_export: true, can_salary: true, can_bank: false,
  missing_items: [{ employee_id: 'm1', employee: 'Marie Ilunga', code: 'FEUILLE_NON_VALIDEE', day: '2026-06-08', department: 'Étages' }],
  people: [{ employee_id: 'm1', employee: 'Marie Ilunga', number: 'S00001', lines: payLines }],
}
const payList = { legal_entity: 'Lac SARL', today: '2026-07-02', next_starts_on: '2026-07-01', can_open: false, can_export: true, periods: [payPeriod] }

test('paie : la clôture attend ce qui manque, ou un motif pour la personne', async () => {
  const live = pointOfSale('/periode-paie', ['payroll_period.close'], {
    'GET /api/v1/hr/payroll-periods @e1': [200, payList], 'GET /api/v1/hr/payroll-periods/pp1 @e1': [200, payDetail],
    'POST /api/v1/hr/payroll-periods/pp1/waive @e1': [204, null], 'POST /api/v1/hr/payroll-periods/pp1/close @e1': [200, payPeriod],
    'GET /api/v1/hr/payroll-periods/pp1/items?employee=m1 @e1': [200, [{ element: 'heures_normales', label: 'Heures normales', unit: 'minutes', value: '-60.00', currency: '', pay: '', source: 'feuille', day: '2026-05-04', fact_starts_on: '2026-05-01' }]],
  })
  expect(await screen.findByText('Feuille à valider : 08/06/2026')).toBeTruthy()
  expect((screen.getByRole('button', { name: 'Clôturer' }) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByText('−1 h 00')).toBeTruthy()
  expect(screen.getByText('180 h 00')).toBeTruthy()
  expect(screen.getByText(/n’a pas de code pour le logiciel de paie/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Origine des éléments de Marie Ilunga' }))
  expect(await screen.findByText(/régularise la période du 01\/05\/2026/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Passer outre pour Marie Ilunga' }))
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'En congé' } })
  live['GET /api/v1/hr/payroll-periods/pp1 @e1'] = [200, { ...payDetail, waivers: [{ employee_id: 'm1', employee: 'Marie Ilunga', reason: 'En congé', author: 'Rita Kanku' }] }]
  fireEvent.click(screen.getByRole('button', { name: 'Passer outre' }))
  expect(await screen.findByText('Rita Kanku : En congé')).toBeTruthy()
  expect(lastBody('POST', '/waive')).toEqual({ employee_id: 'm1', reason: 'En congé' })
  fireEvent.click(screen.getByRole('button', { name: 'Clôturer' }))
  expect(screen.getByText(/ne se rouvre pas/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Clôturer définitivement' }))
  await waitFor(() => expect(lastBody('POST', '/pp1/close')).toEqual({ version: 2 }))
})

test('paie : la première période se choisit, l’export porte un motif et expire', async () => {
  URL.createObjectURL = () => 'blob:essai'
  const made = { id: 'x1', number: 1, name: 'paie.xlsx', file_format: 'xlsx', file_layout: 'lignes', reason: 'Paie', with_salary: true, with_bank: false, sha256: 'abcdef0123456789', author: 'Rita Kanku', created_at: '2026-07-02T08:00:00Z', expires_on: '2026-08-01', available: false }
  const live = pointOfSale('/periode-paie', ['payroll_period.close', 'payroll_period.export'], {
    'GET /api/v1/hr/payroll-periods @e1': [200, { ...payList, next_starts_on: null, can_open: true, periods: [] }], 'POST /api/v1/hr/payroll-periods @e1': [201, payPeriod],
    'GET /api/v1/hr/payroll-periods/pp1 @e1': [200, { ...payDetail, period: { ...payPeriod, status: 'exportee', closed_at: '2026-07-02T08:00:00Z', closed_by: 'Rita Kanku' }, missing_items: [], exports: [made] }],
    'POST /api/v1/hr/payroll-periods/pp1/export @e1': [201, made], 'GET /api/v1/hr/payroll-exports/x1/file @e1': [200, 'x'],
  })
  fireEvent.change(await screen.findByLabelText('Premier jour'), { target: { value: '2026-06-01' } })
  expect((screen.getByLabelText('Dernier jour') as HTMLInputElement).value).toBe('2026-06-30')
  live['GET /api/v1/hr/payroll-periods @e1'] = [200, { ...payList, periods: [{ ...payPeriod, status: 'exportee' }] }]
  fireEvent.click(screen.getByRole('button', { name: 'Ouvrir cette période' }))
  await waitFor(() => expect(lastBody('POST', '/hr/payroll-periods')).toEqual({ starts_on: '2026-06-01', ends_on: '2026-06-30' }))
  expect(await screen.findByText(/Fichier expiré/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Télécharger/ })).toBeNull()
  expect(screen.queryByLabelText('Ajouter le compte de paiement')).toBeNull()
  fireEvent.click(screen.getByLabelText('Ajouter le salaire de base'))
  fireEvent.change(screen.getByLabelText('Motif de l’export'), { target: { value: 'Paie de juin' } })
  fireEvent.click(screen.getByRole('button', { name: 'Exporter' }))
  await waitFor(() => expect(lastBody('POST', '/pp1/export')).toEqual({ reason: 'Paie de juin', file_format: 'xlsx', file_layout: 'lignes', with_salary: true, with_bank: false }))
})

const payEntry = { id: 'z1', employee_id: 'm1', employee: 'Marie Ilunga', number: 'S00001', rubric: 'Casse', kind: 'retenue', amount: '20.00', currency: 'USD', starts_on: '2026-06-10', repeats: false, ends_on: null, note: 'Vaisselle', status: 'proposee', answer: '', author: 'Rita Kanku', decider: '', has_file: true, can_decide: true, can_change: false, version: 1 }

test('primes et retenues : une retenue demande une pièce, un refus demande un motif', async () => {
  pointOfSale('/primes-retenues', ['payroll_item.view', 'payroll_item.create'], {
    'GET /api/v1/hr/payroll-items?page=1&status=proposee @e1': [200, { count: 1, next: null, results: [payEntry] }],
    'GET /api/v1/hr/payroll-items/options @e1': [200, { legal_entity: 'Lac SARL', currency: 'USD', currencies: ['CDF', 'USD'], rubrics: [{ id: 'r1', name: 'Casse', kind: 'retenue', status: 'actif', version: 1 }], employees: [{ id: 'm1', number: 'S00001', name: 'Marie Ilunga' }] }],
    'POST /api/v1/hr/payroll-items/z1/decide @e1': [200, payEntry], 'POST /api/v1/hr/payroll-items @e1': [201, payEntry],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Refuser : Casse, Marie Ilunga' }))
  fireEvent.change(screen.getByLabelText('Motif'), { target: { value: 'Non prévu' } })
  fireEvent.click(screen.getByRole('button', { name: 'Refuser' }))
  await waitFor(() => expect(lastBody('POST', '/z1/decide')).toEqual({ version: 1, accepted: false, answer: 'Non prévu' }))
  fireEvent.click(screen.getByRole('button', { name: 'Saisir un montant' }))
  expect((await screen.findByLabelText('Pièce (facultatif)') as HTMLInputElement).required).toBe(false)
  fireEvent.change(screen.getByLabelText('Rubrique'), { target: { value: 'r1' } })
  expect((screen.getByLabelText('Pièce (PDF ou photo)') as HTMLInputElement).required).toBe(true)
  expect(screen.getByText(/légale que dans certains cas/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Montant'), { target: { value: '1 020,50' } })
  fireEvent.submit(screen.getByRole('form', { name: 'Saisir un montant' }))
  await waitFor(() => expect(sentTo('/hr/payroll-items').some((c) => c[1]?.body instanceof FormData)).toBe(true))
  const form = sentTo('/hr/payroll-items').find((c) => c[1]?.body instanceof FormData)![1]!.body as unknown as FormData
  expect([form.get('amount'), form.get('repeats'), form.has('file')]).toEqual(['1020.50', 'false', false])
})

const journeyTask = { id: 'k1', label: 'Badge rendu', owner: 'chef', person: 'Chloé Mbuyi', due_on: '2026-01-10', closed_at: null, closed_by: '', waived_reason: '', can_do: true, version: 1 }
const departure = {
  id: 'j1', kind: 'depart', status: 'en_cours', employee_id: 'm1', employee: 'Marie Ilunga', day: '2026-01-10', tasks_done: 0, tasks_total: 1, tasks_late: 1, version: 2, reason: 'demission', announced_on: '2026-01-01', access: 'fin_journee', has_account: true,
  closed_by: '', closed_at: null, can_run: true, can_change: false, can_complete: true, people: [], to_return: { items: [], laundry: false, uniforms: [] }, tasks: [journeyTask],
}

test('un départ ne se termine qu’une fois chaque tâche faite ou écartée avec un motif', async () => {
  const live = pointOfSale('/arrivees-departs/j1', ['employee.view', 'employment_contract.terminate'], {
    'GET /api/v1/hr/journeys/j1 @e1': [200, departure], 'POST /api/v1/hr/journey-tasks/k1 @e1': [200, departure], 'POST /api/v1/hr/journeys/j1/complete @e1': [200, departure],
  })
  expect((await screen.findByRole('button', { name: 'Terminer le départ' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Ne pas faire : Badge rendu' }))
  fireEvent.change(screen.getByLabelText('Pourquoi cette tâche ne sera-t-elle pas faite ?'), { target: { value: 'Badge perdu' } })
  live['GET /api/v1/hr/journeys/j1 @e1'] = [200, { ...departure, tasks_done: 1, tasks: [{ ...journeyTask, closed_at: '2026-01-11T08:00:00Z', waived_reason: 'Badge perdu' }] }]
  fireEvent.click(screen.getByRole('button', { name: 'Écarter la tâche' }))
  await waitFor(() => expect(lastBody('POST', '/journey-tasks/k1')).toEqual({ version: 1, done: false, waived_reason: 'Badge perdu' }))
  expect(await screen.findByText('Non fait')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Terminer le départ' }))
  fireEvent.click(screen.getByRole('button', { name: 'Terminer et archiver' }))
  await waitFor(() => expect(lastBody('POST', '/j1/complete')).toEqual({ version: 2 }))
})

test('préparer un départ montre ses effets avant de l’enregistrer', async () => {
  const preview = { notice: { applies: true, days: null, earliest: null }, contracts: ['Lac SARL'], shifts: 2, leaves: 1, items: [], uniforms: [{ label: 'Tablier', establishment: 'Hôtel', quantity: 2, issued_on: '2026-01-01', by_name: true }], has_account: true, last_admin: true, leads: ['Étages'], balances: [{ counter: 'recuperation', available: '1.50' }] }
  pointOfSale('/salaries/m1', ['employee.view', 'employee.view_all', 'employment_contract.terminate'], {
    ...hrReplies, 'GET /api/v1/hr/employees/m1 @e1': [200, { ...marieFile, account: { id: 'x', name: 'Marie', login: 'marie', status: 'active' } }], 'GET /api/v1/hr/journeys?employee=m1 @e1': [200, []],
    'GET /api/v1/hr/employees/m1/departure?day=2026-02-28&reason=licenciement&announced_on=2026-01-15 @e1': [200, preview],
    'POST /api/v1/hr/employees/m1/departure @e1': [201, departure], 'GET /api/v1/hr/journeys/j1 @e1': [200, departure],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Préparer un départ' }))
  fireEvent.change(screen.getByLabelText('Dernier jour de travail'), { target: { value: '2026-02-28' } })
  fireEvent.change(screen.getByLabelText('Annoncé le'), { target: { value: '2026-01-15' } })
  fireEvent.change(screen.getByLabelText('Motif de la fin'), { target: { value: 'licenciement' } })
  fireEvent.click(screen.getByRole('button', { name: 'Voir les effets' }))
  expect(await screen.findByText(/aucune règle n’est validée/)).toBeTruthy()
  for (const text of ['2 créneaux publiés sont libérés.', '1 absence est annulée ou raccourcie.', /dernier administrateur/, /dirige : Étages/, /reconnu au nom/]) expect(screen.getByText(text)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /^Enregistrer le départ/ }))
  await waitFor(() => expect(lastBody('POST', '/m1/departure')).toEqual({ day: '2026-02-28', reason: 'licenciement', announced_on: '2026-01-15', access: 'fin_journee' }))
  expect(await screen.findByRole('heading', { name: 'Départ de Marie Ilunga' })).toBeTruthy()
})

test('la matrice répond : qui est secouriste ce jour-là ?', async () => {
  const cell = { training_id: 'f1', expires_on: null, required: true }
  const person = { department: 'Étages', position: 'Femme de chambre' }
  pointOfSale('/formations', ['training.view'], {
    [`GET /api/v1/hr/skills-matrix?day=${new Date().toLocaleDateString('sv')}&working=false @e1`]: [200, {
      day: '2026-01-10', departments: [], trainings: [{ id: 'f1', name: 'Secourisme' }],
      people: [{ ...person, employee_id: 'm1', employee: 'Marie Ilunga', cells: [{ ...cell, state: 'valable' }] }, { ...person, employee_id: 'm2', employee: 'Paul Kabeya', cells: [{ ...cell, state: 'manquante' }] }],
    }],
  })
  expect(await screen.findByText('Manquante')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('À jour pour'), { target: { value: 'f1' } })
  expect(screen.queryByText('Paul Kabeya')).toBeNull()
  expect(screen.getByText('Marie Ilunga')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Prévoir une séance' })).toBeNull()
})

test('mon espace : une tâche confiée se coche, le matériel et les certificats se lisent', async () => {
  const me = {
    name: 'Chloé Mbuyi', number: 'S00001', phone: '', place: null, today: '2026-01-11', coming: [], to_confirm: [], documents: [], bank: [], contracts: [],
    tasks: [{ id: 'k1', kind: 'depart', employee: 'Marie Ilunga', label: 'Badge rendu', due_on: '2026-01-10', version: 3 }],
    items: [{ id: 'i1', label: 'Badge', reference: 'B-17', issued_on: '2026-01-02' }], tips: [], certificates: [{ id: 'c1', training: 'Secourisme', issued_on: '2024-01-01', expires_on: '2026-01-01', has_file: false }],
  }
  pointOfSale('/mon-espace', [], {
    'GET /api/v1/hr/me': [200, { employee: me }], 'POST /api/v1/hr/me/tasks/k1': [204, null], 'GET /api/v1/hr/me/leave': [200, ownLeave], 'GET /api/v1/hr/me/swaps': [200, []],
    'GET /api/v1/hr/me/week?week=2026-01-05': [200, { week: '2026-01-05', shifts: [], teams: [] }], 'GET /api/v1/hr/me/timesheets?week=2026-01-05': [200, { week: '2026-01-05', code: 'aucun', rows: [], hours: null, rates: hourRates }],
  })
  expect(await screen.findByText('En retard')).toBeTruthy()
  expect(screen.getByText('Expiré')).toBeTruthy()
  expect(screen.getByText(/B-17/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'C’est fait : Badge rendu' }))
  await waitFor(() => expect(lastBody('POST', '/me/tasks/k1')).toEqual({ version: 3 }))
})

const ownShift = { id: 'q1', day: '2026-01-12', starts: '07:00', ends: '15:00', break_minutes: 0, minutes: 480, letter: 'M', position: 'Femme de chambre', department: 'Étages', establishment: 'Hôtel du Lac' }
const theirShift = { ...ownShift, id: 'q2', day: '2026-01-14' }
const swap = { id: 'w1', status: 'acceptee', giver: 'Marie Ilunga', taker: 'Rose Mbala', shift: ownShift, return_shift: null, note: 'Examen', reason: '', decided_by: '', mine: false, version: 2 }
const maries = { name: 'Marie Ilunga', number: 'S00001', phone: '', place: null, today: '2026-01-07', coming: [ownShift], to_confirm: [], documents: [], bank: [], certificates: [], items: [], tasks: [], contracts: [], tips: [{ outlet: 'Bar', starts_on: '2026-01-01', ends_on: '2026-01-06', minutes: 480, amount: '12.50', currency: 'USD' }] }
const marieAtHome = (swaps: object[]): Record<string, Reply> => ({
  'GET /api/v1/hr/me': [200, { employee: maries }], 'GET /api/v1/hr/me/swaps': [200, swaps], 'GET /api/v1/hr/me/leave': [200, ownLeave],
  'GET /api/v1/hr/me/week?week=2026-01-05': [200, { week: '2026-01-05', shifts: [], teams: [] }], 'GET /api/v1/hr/me/timesheets?week=2026-01-05': [200, { week: '2026-01-05', code: 'aucun', rows: [], hours: null, rates: hourRates }],
})

test('mon espace : proposer un créneau, en prendre un en retour, lire ses pourboires', async () => {
  pointOfSale('/mon-espace', [], {
    ...marieAtHome([]), 'GET /api/v1/hr/me/swaps/options?shift=q1': [200, [{ id: 'm2', name: 'Rose Mbala', shifts: [theirShift] }]], 'POST /api/v1/hr/me/swaps': [204, null],
  })
  expect(await screen.findByText(/12,50/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Échanger : lundi 12/01/2026' }))
  fireEvent.change(await screen.findByLabelText('Proposer à'), { target: { value: 'm2' } })
  fireEvent.change(screen.getByLabelText('Je prends en retour'), { target: { value: 'q2' } })
  fireEvent.click(screen.getByRole('button', { name: 'Proposer l’échange' }))
  await waitFor(() => expect(sentTo('/hr/me/swaps')).toHaveLength(1))
  expect(lastBody('POST', '/hr/me/swaps')).toEqual({ shift_id: 'q1', colleague_id: 'm2', return_shift_id: 'q2', note: '' })
})

test('mon espace : un échange proposé au service se prend, le sien se retire', async () => {
  pointOfSale('/mon-espace', [], {
    ...marieAtHome([{ ...swap, status: 'proposee', taker: '', giver: 'Rose Mbala', shift: theirShift, side: 'libre', version: 1 }, { ...swap, id: 'w2', side: 'donne', mine: true }]),
    'POST /api/v1/hr/me/swaps/w1/answer': [204, null],
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Je le prends/ }))
  await waitFor(() => expect(lastBody('POST', '/w1/answer')).toEqual({ action: 'accepter', version: 1 }))
  expect(screen.getAllByRole('button', { name: /^Retirer/ })).toHaveLength(1)
})

test('le chef valide un échange après les contrôles, avec un motif si une alerte apparaît', async () => {
  pointOfSale('/planning-equipe?semaine=2026-01-05', [...planner, 'shift.override'], {
    ...planningReplies([]), 'GET /api/v1/hr/shift-swaps @e1': [200, { waiting: [swap, { ...swap, id: 'w2', mine: true }], recent: [] }],
    'GET /api/v1/hr/shift-swaps/w1/check @e1': [200, { issues: [shortRest] }], 'POST /api/v1/hr/shift-swaps/w1/approve @e1': [204, null],
  })
  expect(await screen.findByText(/une autre personne le valide/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /^Examiner/ }))
  fireEvent.change(await screen.findByLabelText('Motif pour publier malgré les alertes'), { target: { value: 'Accord' } })
  fireEvent.click(screen.getByRole('button', { name: 'Valider l’échange' }))
  await waitFor(() => expect(lastBody('POST', '/w1/approve')).toEqual({ version: 2, override_reason: 'Accord' }))
})

test('besoins calculés : le chef garde ce qui convient', async () => {
  const proposal = { key: 'k1', day: '2026-01-05', source: 'menage', starts: '08:00', ends: '16:00', position: 'Femme de chambre', count: 3, current: 2, reasons: [{ departures: 35, stayovers: 20, arrivals: null, points: '45.00', reserved: null, average: null, capacity: '15.00', outlet: '', event: '', label: '', people: null }] }
  pointOfSale('/planning-equipe?semaine=2026-01-05', planner, {
    ...planningReplies([]), 'GET /api/v1/hr/staffing-proposals?department=s1&week=2026-01-05 @e1': [200, [proposal, { ...proposal, key: 'k2', day: '2026-01-06', current: null }, { ...proposal, key: 'k3', day: '2026-01-08', current: 3 }]],
    'POST /api/v1/hr/staffing-proposals @e1': [204, null],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Besoins calculés' }))
  expect((await screen.findAllByText('Départs : 35, recouches : 20. Points : 45, à 15 par personne'))).toHaveLength(2)
  expect(screen.getByText('remplace 2 personnes')).toBeTruthy()
  fireEvent.click(screen.getByLabelText(/^mardi 06\/01\/2026/))
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer 1 besoin' }))
  await waitFor(() => expect(lastBody('POST', '/hr/staffing-proposals')).toEqual({ department_id: 's1', week: '2026-01-05', keys: ['k1'] }))
})

const tipPool = { id: 'p1', outlet: 'Bar', starts_on: '2026-01-01', ends_on: '2026-01-07', amount: '300.00', currency: 'USD', status: 'calculee', version: 1 }
const tipDetail = { ...tipPool, manual: false, methods: ['heures'], created_by: 'Rita Kanku', distributed_by: '', distributed_at: null, waiting: 0, mine: false, shares: [{ employee: 'Marie Ilunga', minutes: 2400, parts: '40.0000', amount: '300.00' }], lines: [{ day: '2026-01-02', server: 'Marie Ilunga', amount: '300.00' }] }
const tipDesk = { pending: [{ outlet_id: 'o1', outlet: 'Bar', currency: 'USD', first: '2026-01-08', last: '2026-01-09', amount: '20.00' }], pools: [tipPool], rules: [], options: { outlets: [{ id: 'o1', name: 'Bar' }], departments: [{ id: 's1', name: 'Étages' }], positions: hrOptions.positions, people: [{ id: 'm1', name: 'Marie Ilunga' }], currencies: ['CDF', 'USD'] } }

test('pourboires : calculer, puis confirmer en deux temps', async () => {
  pointOfSale('/pourboires', ['tip_pool.manage'], {
    'GET /api/v1/hr/tip-pools @e1': [200, tipDesk], 'POST /api/v1/hr/tip-pools @e1': [201, tipDetail], 'GET /api/v1/hr/tip-pools/p1 @e1': [200, tipDetail],
    'POST /api/v1/hr/tip-pools/p1/distribute @e1': [200, { ...tipDetail, status: 'repartie' }],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Répartir : Bar, USD' }))
  fireEvent.click(screen.getByRole('button', { name: 'Calculer les parts' }))
  await waitFor(() => expect(lastBody('POST', '/hr/tip-pools')).toEqual({ outlet_id: 'o1', currency: 'USD', starts_on: '2026-01-08', ends_on: '2026-01-09' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Confirmer la répartition' }))
  expect(sentTo('/distribute')).toHaveLength(0)
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer' }))
  await waitFor(() => expect(lastBody('POST', '/p1/distribute')).toEqual({ version: 1 }))
})

test('pourboires : une saisie à la main et une règle pondérée', async () => {
  pointOfSale('/pourboires', ['tip_pool.manage'], { 'GET /api/v1/hr/tip-pools @e1': [200, { ...tipDesk, pending: [], pools: [] }], 'POST /api/v1/hr/tip-pools @e1': [201, tipDetail], 'POST /api/v1/hr/tip-rules @e1': [204, null] })
  fireEvent.click(await screen.findByRole('button', { name: 'Saisir des pourboires' }))
  fill('Lieu ou équipe', 'Bar')
  fireEvent.change(screen.getByLabelText('Devise'), { target: { value: 'USD' } })
  fill('Du', '2026-01-01')
  fill('Au (compris)', '2026-01-02')
  fill('Jour, ligne 1', '2026-01-01')
  fill('Montant, ligne 1', '1 250,50')
  fireEvent.click(screen.getByRole('button', { name: 'Calculer les parts' }))
  await waitFor(() => expect(lastBody('POST', '/hr/tip-pools')).toEqual({ label: 'Bar', currency: 'USD', starts_on: '2026-01-01', ends_on: '2026-01-02', lines: [{ day: '2026-01-01', employee_id: null, amount: '1250.50' }] }))
  fireEvent.click(screen.getByRole('button', { name: 'Nouvelle règle' }))
  fireEvent.change(screen.getByLabelText('Partage'), { target: { value: 'heures_ponderees' } })
  fill('À partir du', '2026-02-01')
  fireEvent.click(screen.getByLabelText('Étages'))
  fill('Femme de chambre', '0,5')
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(lastBody('POST', '/hr/tip-rules')).toEqual({ outlet_id: 'o1', method: 'heures_ponderees', valid_from: '2026-02-01', department_ids: ['s1'], weights: [{ position_id: 'f1', weight: '0.5' }] }))
})

test('rapports : sous cinq personnes, aucun motif d’absence', async () => {
  const rh = {
    first: '2026-01-01', last: '2026-01-31', until: '2026-01-31', headcount: { total: 2, rows: [{ department: 'Étages', kind: 'duree_indeterminee', count: 1 }, { department: 'Étages', kind: '', count: 1 }] },
    moves: { arrivals: 1, departures: 0, average: '1.5', rate: '0.0000' }, time: [{ department: 'Étages', planned: 960, worked: 480, absent: 480, rate: '0.3333', unvalidated: 1 }],
    absences: { few: true, unknown: 0, reasons: [] }, overtime: { rows: [], detail: [], more: 0, unsorted: 0 }, rooms: null, covers: [], leaves: { total: '0', rows: [] }, certificates: [],
  }
  pointOfSale('/rapports-rh?du=2026-01-01&au=2026-01-31', ['hr_report.view'], { 'GET /api/v1/hr/options @e1': [200, hrOptions], 'GET /api/v1/hr/reports?first=2026-01-01&last=2026-01-31 @e1': [200, rh] })
  expect(await screen.findByText(/pour ne désigner personne/)).toBeTruthy()
  expect(screen.getByText('33,3 %')).toBeTruthy()
  expect(screen.getByText('Aucun contrat signé')).toBeTruthy()
})

test('réglages : une règle de ménage dit les points et la capacité', async () => {
  pointOfSale('/reglages-rh', ['hr_config.manage'], {
    'GET /api/v1/hr/staffing-rules @e1': [200, { rules: [], sources: ['menage', 'couverts'], outlets: [{ id: 'o1', name: 'Bar' }] }], 'POST /api/v1/hr/staffing-rules @e1': [204, null],
    'GET /api/v1/hr/departments @e1': [200, [{ id: 's1', name: 'Étages', manager_id: null, manager: '', manager_has_account: false, status: 'actif', version: 1 }]], 'GET /api/v1/hr/positions @e1': [200, []],
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Ajouter une règle' }))
  fireEvent.change(await screen.findByLabelText('Service'), { target: { value: 's1' } })
  fill('Début', '08:00')
  fill('Fin', '16:00')
  fill('Points pour un départ', '1')
  fill('Points pour une recouche', '0,5')
  fill('Points par personne et par jour', '15')
  fireEvent.submit(screen.getByLabelText('Points pour un départ').closest('form')!)
  await waitFor(() => expect(lastBody('POST', '/hr/staffing-rules')).toEqual({ department_id: 's1', source: 'menage', position_id: null, outlet_id: null, team: '', capacity: '15', departure_points: '1', stayover_points: '0.5', starts: '08:00', ends: '16:00' }))
})

const asking = {
  purpose: 'offres', text_id: 't1', language: 'fr', body: 'Voulez-vous nos offres ?',
  choices: [{ contact_id: 'c1', channel: 'email', value: 'awa@example.test', label: 'a•••@example.test', state: 'aucun' }],
}
const bodyOf = (method: string, url: string) => {
  const call = vi.mocked(fetch).mock.calls.find(([u, init]) => String(u) === url && init?.method === method)
  return JSON.parse(String(call?.[1]?.body))
}

test('centre de préférences : rien n’est choisi d’avance, puis le client accepte ou arrête tout', async () => {
  const url = '/api/v1/crm/public/preferences/jeton'
  open('/mes-preferences/jeton', {
    'GET /api/v1/me': [403, { code: 'NON_AUTHENTIFIE' }],
    [`GET ${url}`]: [200, {
      hotel: 'Hôtel du Lac', texts: [{ purpose: 'offres', text_id: 't1', body: 'Voulez-vous nos offres ?' }],
      contacts: [{ contact_id: 'c1', label: 'a•••@example.test', lines: [
        { channel: 'email', purpose: 'offres', state: 'aucun', may_accept: true },
      ] }],
    }],
    [`POST ${url}`]: [204, null],
  })
  const yes = await screen.findByRole('button', { name: 'Oui' })
  const no = screen.getByRole('button', { name: 'Non' })
  expect([yes, no].map((b) => b.getAttribute('aria-pressed'))).toEqual(['false', 'false'])
  expect(yes.className).toBe(no.className)
  const save = screen.getByRole('button', { name: 'Enregistrer mes choix' }) as HTMLButtonElement
  expect(save.disabled).toBe(true)
  fireEvent.click(yes)
  fireEvent.click(save)
  expect(await screen.findByText('Vos choix sont enregistrés.')).toBeTruthy()
  expect(bodyOf('POST', url)).toEqual({ answers: [{ contact_id: 'c1', channel: 'email', text_id: 't1' }], withdrawals: [] })
  vi.mocked(fetch).mockClear()
  fireEvent.click(screen.getByRole('button', { name: 'Ne plus rien recevoir' }))
  await vi.waitFor(() => expect(bodyOf('POST', url)).toEqual({ everything: true }))
})

test('pré-enregistrement : la question d’accord part avec la fiche', async () => {
  const url = '/api/v1/pms/public/pre-registration/jeton'
  open('/pre-enregistrement/jeton', {
    'GET /api/v1/me': [403, { code: 'NON_AUTHENTIFIE' }],
    [`GET ${url}`]: [200, {
      hotel: 'Hôtel du Lac', arrival: '2030-01-01', departure: '2030-01-03', room_type: 'Double', submitted: false, consents: [asking],
    }],
    [`POST ${url}`]: [204, null],
  })
  expect(await screen.findByText('Voulez-vous nos offres ?')).toBeTruthy()
  for (const [label, value] of [['Prénom', 'Awa'], ['Nom', 'Diallo'], ['Numéro de la pièce', 'OP-1']]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } })
  }
  fireEvent.click(screen.getByRole('button', { name: 'Non' }))
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer ma fiche' }))
  expect(await screen.findByText(/votre fiche est reçue/)).toBeTruthy()
  expect(bodyOf('POST', url).consents).toEqual([{ text_id: 't1', contact_id: 'c1', channel: 'email', decision: 'refus' }])
})

test('réglages de la relation client : un brouillon se publie, un texte publié ne se modifie plus', async () => {
  const here = { ...context(), establishment: { id: 'e1', permissions: ['crm_config.manage'], modules: { crm: 'actif' } } }
  const text = { purpose: 'offres', language: 'fr', body: 'Texte A', version: null, published_at: null, withdrawn_at: null, revision: 3, senders: [{ id: 's1', name: 'Kivu SARL' }] }
  open('/reglages-crm', {
    'GET /api/v1/me': [200, { ...me, organisations: [me.organisations[0]] }],
    'GET /api/v1/me/context': [200, here],
    'GET /api/v1/crm/consent-texts': [200, {
      entities: [{ id: 's1', name: 'Kivu SARL' }],
      texts: [{ ...text, id: 'x1', state: 'brouillon' }, { ...text, id: 'x2', body: 'Texte B', version: 1, published_at: '2030-01-01T10:00:00Z', state: 'presente' }],
    }],
    'POST /api/v1/crm/consent-texts/x1/publish': [200, {}],
  })
  expect(await screen.findByText('Texte B')).toBeTruthy()
  expect(screen.getAllByRole('button', { name: 'Modifier' })).toHaveLength(1)
  vi.stubGlobal('confirm', () => true)
  fireEvent.click(screen.getByRole('button', { name: 'Publier' }))
  await vi.waitFor(() => expect(bodyOf('POST', '/api/v1/crm/consent-texts/x1/publish')).toEqual({ revision: 3 }))
})

test('fiche client : une mesure ouvre ses faits et les montants ne se chargent qu’à la demande', async () => {
  const permissions = ['customer_profile.view', 'customer_profile.view_amounts']
  const here = { ...context(), establishment: { id: 'e1', permissions, modules: { crm: 'actif' } } }
  const timeline = '/api/v1/crm/profiles/c1/timeline?page=1'
  const amounts = '/api/v1/crm/profiles/c1/amounts'
  const stay = {
    id: 'f1', kind: 'stay', occurred_on: '2030-01-01', starts_on: '2030-01-01', ends_on: '2030-01-03', reference: 'R-1',
    detail: '', done: true, main: true, nights: 2, covers: 0, establishment: 'Hôtel du Lac',
  }
  open('/historique-clients/c1', {
    'GET /api/v1/me': [200, { ...me, organisations: [me.organisations[0]] }],
    'GET /api/v1/me/context': [200, here],
    'GET /api/v1/crm/profiles/c1': [200, {
      customer_id: 'c1', number: 'CLI-1', name: 'Awa Diallo', kind: 'personne', status: 'actif', language: '', company_id: 'c2', company: 'Transco',
      contacts: [], elsewhere: true, next_reservation: null, establishments: [], travellers: [],
      measures: { stays: 1, nights: 2, visits: 1, events: 0, stays_year: 1, no_shows: 0, due: 1, last_visit_on: '2030-01-03', returning: false },
    }],
    [`GET ${timeline}`]: [200, { count: 1, next: null, results: [stay] }],
    [`GET ${timeline}&kind=stay`]: [200, { count: 1, next: null, results: [stay] }],
    [`GET ${amounts}`]: [200, {
      totals: [{ currency: 'USD', paid: '38.00', year: '38.00', invoices: 1, average: '38.00' }],
      covered: [{ own_company: true, currency: 'USD', amount: '220.00' }], pieces: [], pieces_total: 0,
    }],
  })
  expect(await screen.findByText('Client connu du groupe')).toBeTruthy()
  expect(await screen.findByText(/2 nuits/)).toBeTruthy()
  const asked = (url: string) => vi.mocked(fetch).mock.calls.some(([u]) => String(u) === url)
  expect(asked(amounts)).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Séjours : 1. Voir le détail' }))
  await vi.waitFor(() => expect(asked(`${timeline}&kind=stay`)).toBe(true))
  fireEvent.click(screen.getByRole('button', { name: 'Voir les montants' }))
  expect(await screen.findByText(/220.*pris en charge par sa société/)).toBeTruthy()
})

test('à savoir : une préférence dite par le client s’ajoute, une remarque ancienne se remplace', async () => {
  const permissions = ['customer_profile.view_summary', 'customer_preference.edit', 'customer_note.create', 'customer.view']
  const here = { ...context(...permissions), establishment: { id: 'e1', permissions, modules: { crm: 'actif' } } }
  const base = '/api/v1/crm/profiles/c1'
  const note = {
    id: 'n1', body: 'A apprécié la chambre 204', visibility: 'etablissement', establishment: 'Hôtel du Lac', author: 'Rosa T', created_at: '2030-01-01T10:00:00Z',
    here: true, correctable: false, replaced: false, hidden_at: null, hidden_by: '', hidden_reason: '',
  }
  open('/clients/c1', {
    'GET /api/v1/me': [200, { ...me, organisations: [me.organisations[0]] }],
    'GET /api/v1/me/context': [200, here],
    'GET /api/v1/socle/customers/c1': [200, {
      id: 'c1', number: 'CLI-1', kind: 'personne', status: 'actif', display_name: 'Awa Diallo', first_name: 'Awa', last_name: 'Diallo', company_name: '', version: 1,
      contacts: [], addresses: [], tax_identifiers: [], is_walk_in: false, is_merged: false,
    }],
    [`GET ${base}/summary`]: [200, {
      stays: 1, visits: 0, events: 0, last_visit_on: null, returning: false, elsewhere: false, birthday: '2030-03-14',
      preferences: [{ label: 'Lit double', source: 'client', state: 'a_verifier' }],
    }],
    [`GET ${base}/preferences`]: [200, { preferences: [], birthday_known: true, birthday: null }],
    [`GET ${base}/notes`]: [200, [note]],
    'GET /api/v1/crm/preference-types': [200, [
      { code: 'etage_eleve', family: 'chambre', label: 'Étage élevé', label_en: '', status: 'active', client_only: false, provided: true },
      { code: 'x', family: 'chambre', label: 'Balcon', label_en: '', status: 'proposee', client_only: false, provided: false },
    ]],
    [`POST ${base}/preferences`]: [204, null],
    'POST /api/v1/crm/notes/n1/replace': [204, null],
  })
  expect(await screen.findByText(/^Anniversaire le/)).toBeTruthy()
  expect(await screen.findByText('(à vérifier)')).toBeTruthy()
  // La réception sait que la date est donnée, sans la lire.
  expect(await screen.findByText(/Donné par le client/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter une préférence' }))
  await screen.findByRole('option', { name: 'Étage élevé' })
  expect(screen.queryByRole('option', { name: 'Balcon' })).toBeNull()
  fireEvent.change(screen.getByLabelText('Préférence'), { target: { value: 'etage_eleve' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer la préférence' }))
  await vi.waitFor(() => expect(bodyOf('POST', `${base}/preferences`)).toEqual({ code: 'etage_eleve', source: 'client' }))
  expect(screen.queryByRole('button', { name: 'Masquer' })).toBeNull()
  fireEvent.click(await screen.findByRole('button', { name: 'Remplacer' }))
  fireEvent.change(screen.getByLabelText(/^Remarque/), { target: { value: 'Préfère la 206' } })
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer la remarque' }))
  await vi.waitFor(() => expect(bodyOf('POST', '/api/v1/crm/notes/n1/replace')).toEqual({ body: 'Préfère la 206', visibility: 'etablissement' }))
})
