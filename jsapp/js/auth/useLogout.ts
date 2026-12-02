import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { fetchPost } from '#/api'
import { endpoints } from '#/api.endpoints'
import type { LogoutResponse } from '#/api/models/logoutResponse'

/**
 * Logs out, then leaves for the IdP when it asks to end its session too (RP-initiated logout), and otherwise reloads
 * onto the site root.
 *
 * Pass `returnHere` to reload the current page instead, e.g. when the user may simply be in the wrong account.
 * Reloading it logged out makes `RequireAuth` send them to the login screen with it as `next`. The IdP's redirect
 * still wins, as its session has to end too.
 */
export const useLogout = ({ returnHere = false }: { returnHere?: boolean } = {}) =>
  useMutation({
    mutationFn: () => fetchPost<LogoutResponse>(endpoints.LOGOUT, {}),
    onSuccess: (data) => {
      const targetUrl = data?.redirect_url
      if (targetUrl && (targetUrl.startsWith('http://') || targetUrl.startsWith('https://'))) {
        window.location.href = targetUrl
        return
      }
      if (returnHere) {
        window.location.reload()
        return
      }
      window.location.replace('')
    },
    onError: () => null,
  })

/**
 * Logs out and reloads onto the login screen (or redirects to the IdP for RP-initiated logout) - the way out of a
 * route blocker. Show `error` on the screen, since a silently failed logout leaves the user stuck.
 *
 * See {@link useLogout} for `returnHere`.
 */
export function useLogoutAndReload({ returnHere = false }: { returnHere?: boolean } = {}) {
  const logout = useLogout({ returnHere })
  const [error, setError] = useState<string>()

  async function logOut() {
    setError(undefined)
    try {
      await logout.mutateAsync()
    } catch {
      // Only a 5xx or a dead connection gets here
      setError(t('Could not log you out. Please try again later.'))
    }
  }

  return { logOut, isPending: logout.isPending, error }
}
