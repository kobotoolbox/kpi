import { useCallback } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { getLoginRouteWithNext } from './nextUrl'

/** Sends somebody to the login screen with the current route as `next`, so they land back on it after signing in. */
export function useGoToLogin() {
  const navigate = useNavigate()
  const { pathname, search } = useLocation()

  return useCallback(() => {
    // `replace`, so Back does not return to the route that just turned them away
    navigate(getLoginRouteWithNext(pathname + search), { replace: true })
  }, [navigate, pathname, search])
}
