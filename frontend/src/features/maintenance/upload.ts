import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useOrganisation } from '@/features/admin/api'
import { upload } from '@/features/socle/billing'
import { shrink } from './shrink'

/** Envoi d'un fichier dès qu'il est choisi ; `fields` l'accompagne. */
export function useUpload<T>(path: string, fields: Record<string, string> = {}, onDone?: (data: T) => void) {
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData()
      form.append('file', await shrink(file))
      for (const [name, value] of Object.entries(fields)) form.append(name, value)
      return upload<T>(path, { organisationId, establishmentId }, form)
    },
    onSuccess: async (data) => {
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      onDone?.(data)
    },
  })
}
