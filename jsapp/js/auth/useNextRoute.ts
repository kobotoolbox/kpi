import { useMemo } from 'react'
import { useLocation } from 'react-router-dom'
import { AUTH_ROUTES } from '#/router/routerConstants'
import { getAuthRouteWithNext, readNextParam, resolveNextRoute } from './nextUrl'

/** Which route `?next=` says to go to, checked for safety - or `null` when it names nothing this app can reach */
export function useNextRoute(): string | null {
  const { search } = useLocation()

  // `window.location` is read inside rather than taken as a dependency: it does not trigger renders, and the only part
  // of it that can change without a page load is the fragment, which is `search` above
  return useMemo(() => resolveNextRoute(readNextParam(window.location.search, search), window.location), [search])
}

/** `authRoute` keeping the current `next`, so moving between auth screens doesn't lose where the user was headed */
export function useAuthRouteWithNext(authRoute: string = AUTH_ROUTES.LOGIN): string {
  return getAuthRouteWithNext(authRoute, useNextRoute())
}
