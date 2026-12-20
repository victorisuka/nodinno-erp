import { useQuery } from '@tanstack/react-query'
import { request } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Me = Schemas['Me']
export type LoginResult = Schemas['LoginResult']
export type Invitation = Schemas['Invitation']
export type MfaSetup = Schemas['MfaSetupResult']

export const useMe = () =>
  useQuery({ queryKey: ['me'], queryFn: () => request<Me>('me'), retry: false })

export const post = <T = void>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body ?? {} })
