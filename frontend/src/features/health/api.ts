import type { components } from '@/api/schema'

export type Health = components['schemas']['Health']

export async function fetchHealth(): Promise<Health> {
  const response = await fetch('/api/v1/health/')
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json()
}
