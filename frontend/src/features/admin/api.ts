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
export type UserPage = { count: number; next: string | null; results: User[] }

/** Organisation active et droits de la personne. Le serveur revérifie chaque appel. */
export const Organisation = createContext<{
  organisationId: string
  membershipId: string
  can: (permission: string) => boolean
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

export function useOrgMutation<T = void, V = unknown>(
  call: (values: V) => { path: string; method?: string; body?: unknown },
  onSuccess?: (data: T) => void,
) {
  const { organisationId } = useOrganisation()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (values: V) => {
      const { path, method = 'POST', body = {} } = call(values)
      return request<T>(path, { method, body, organisationId })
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
