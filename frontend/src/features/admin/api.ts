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
export type Note = Schemas['Note']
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

/** Chaque clé de cache contient l'organisation (spécifications 2.3). */
export function useOrgQuery<T>(path: string, enabled = true) {
  const { organisationId } = useOrganisation()
  return useQuery({
    queryKey: ['org', organisationId, path],
    queryFn: () => request<T>(path, { organisationId }),
    enabled,
  })
}

/** Ressource de l'établissement actif : sa clé de cache le contient aussi. */
export function useHereQuery<T>(path: string, enabled = true) {
  const { organisationId, establishmentId } = useOrganisation()
  return useQuery({
    queryKey: ['org', organisationId, 'here', establishmentId, path],
    queryFn: () => request<T>(path, { organisationId, establishmentId }),
    enabled: !!establishmentId && enabled,
  })
}

export function useOrgMutation<T = void, V = unknown>(
  call: (values: V) => {
    path: string
    method?: string
    body?: unknown
    here?: boolean
    headers?: Record<string, string>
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
        body,
        organisationId,
        establishmentId: here ? establishmentId : null,
        extraHeaders: headers,
      })
    },
    onSuccess: async (data) => {
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      onSuccess?.(data)
    },
  })
}

export type AssignmentValues = {
  role_id: string
  scope: 'organisation' | 'etablissements'
  establishment_ids: string[]
  include_children: boolean
}

export function readAssignment(values: Record<string, string>, ids: string[]): AssignmentValues {
  return {
    role_id: values.role_id,
    scope: values.scope as AssignmentValues['scope'],
    establishment_ids: ids,
    include_children: values.include_children === 'on',
  }
}

export const TYPES = ['hotel', 'restaurant', 'bar', 'evenementiel']
export const STATUSES = ['brouillon', 'actif', 'suspendu', 'ferme']
