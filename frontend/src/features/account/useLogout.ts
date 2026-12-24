import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { post } from '@/features/auth/api'
import { forgetCopies } from '@/features/maintenance/field/store'
import { useActiveOrganisation } from './store'

export function useLogout() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { choose } = useActiveOrganisation()
  return useMutation({
    mutationFn: () => post('auth/logout'),
    onSuccess: () => {
      choose(null)
      forgetCopies()
      queryClient.clear()
      navigate('/connexion')
    },
  })
}
