import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext } from 'react'
import { request } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type User = Schemas['User']
export type UserCreated = Schemas['UserCreated']
export type Assignment = Schemas['Assignment']
export type Effective = Schemas['Effective']
export type Role = Schemas['Role']
export type RoleDetail = Schemas['RoleDetail']
export type Permission = Schemas['Permission']
export type Group = Schemas['Group']
export type Impact = Schemas['Impact']
export type Establishment = Schemas['Establishment']
export type Context = Schemas['Context']
export type Place = Schemas['Place']
export type MenuGroup = Schemas['Menu']
export type LegalEntity = Schemas['LegalEntity']
export type Module = Schemas['Module']
export type ModuleState = Schemas['ModuleState']
export type Setup = Schemas['Setup']
export type EstablishmentCreated = Schemas['EstablishmentCreated']
export type Paginated<T> = { count: number; next: string | null; results: T[] }
export type UserPage = { count: number; next: string | null; results: User[] }

/** Organisation et établissement actifs, droits de la personne. Le serveur revérifie tout. */
export const Organisation = createContext<{
  organisationId: string
  // null pendant un accès support : le technicien n'est pas membre.
  membershipId: string | null
  /** Détenu quelque part dans l'organisation : sert à montrer les écrans d'administration. */
  can: (permission: string) => boolean
  establishmentId: string | null
  establishments: Place[]
  menus: MenuGroup[]
  /** Droit effectif dans l'établissement actif, module compris. */
  canHere: (permission: string) => boolean
} | null>(null)

export function useOrganisation() {
  const value = useContext(Organisation)
  if (!value) throw new Error('Organisation non choisie')
  return value
}

/**
 * Une liste paginée garde son contenu pendant qu'on tape dans un filtre : sinon l'écran se vide et
 * le champ perd le curseur à chaque lettre. Jamais d'un établissement ou d'un écran à l'autre.
 */
function sameList(key: readonly unknown[], old: readonly unknown[] | undefined) {
  const [path, query = ''] = String(key[key.length - 1]).split('?')
  return new URLSearchParams(query).has('page')
    && old?.length === key.length
    && key.slice(0, -1).every((part, i) => old[i] === part)
    && String(old[old.length - 1]).split('?')[0] === path
}

/** Chaque clé de cache contient l'organisation (spécifications 2.3). */
export function useOrgQuery<T>(path: string, enabled = true) {
  const { organisationId } = useOrganisation()
  const queryKey = ['org', organisationId, path]
  return useQuery({
    queryKey,
    placeholderData: (previous, from) => (sameList(queryKey, from?.queryKey) ? previous : undefined),
    queryFn: () => request<T>(path, { organisationId }),
    enabled,
  })
}

/** Ressource de l'établissement actif : sa clé de cache le contient aussi. `every` : relecture régulière (ms). */
export function useHereQuery<T>(path: string, enabled = true, every?: number) {
  const { organisationId, establishmentId } = useOrganisation()
  const queryKey = ['org', organisationId, 'here', establishmentId, path]
  return useQuery({
    queryKey,
    placeholderData: (previous, from) => (sameList(queryKey, from?.queryKey) ? previous : undefined),
    queryFn: () => request<T>(path, { organisationId, establishmentId }),
    enabled: !!establishmentId && enabled,
    refetchInterval: every,
  })
}

export function useOrgMutation<T = void, V = unknown>(
  call: (values: V) => {
    path: string
    method?: string
    body?: unknown
    here?: boolean
    headers?: Record<string, string>
    /** Rien n'est enregistré : les écrans ouverts ne se rechargent pas. */
    reads?: boolean
  },
  onSuccess?: (data: T) => void,
) {
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (values: V) => {
      const { path, method = 'POST', body = {}, here = false, headers } = call(values)
      return request<T>(path, {
        method,
        // Une lecture lancée par un geste (donnée sensible, journalisée) part sans corps.
        body: method === 'GET' ? undefined : body,
        organisationId,
        establishmentId: here ? establishmentId : null,
        extraHeaders: headers,
      })
    },
    onSuccess: async (data, values) => {
      if (!call(values).reads) await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      onSuccess?.(data)
    },
  })
}

export type AssignmentValues = {
  role_id: string
  scope: 'organisation' | 'etablissements'
  establishment_ids: string[]
  include_children: boolean
  valid_to: string | null
}

export function readAssignment(values: Record<string, string>, ids: string[]): AssignmentValues {
  return {
    role_id: values.role_id,
    scope: values.scope as AssignmentValues['scope'],
    establishment_ids: ids,
    include_children: values.include_children === 'on',
    // Dernier jour compris : le droit cesse à minuit.
    valid_to: values.valid_to ? new Date(`${values.valid_to}T23:59:59`).toISOString() : null,
  }
}

export const TYPES = ['hotel', 'restaurant', 'bar', 'evenementiel']
export const STATUSES = ['brouillon', 'actif', 'suspendu', 'ferme']
