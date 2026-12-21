import { useAllauthBrowserV1AuthSessionGet } from '#/api/react-query/authentication-allauth-headless'
import { getAuthStatusQueryKey } from './authChangeWatcher'
import { type AuthStatus, getAuthStatus } from './authStatus'

// Who is signed in, according to allauth - the live answer (something `profileStore.isLoggedIn` fails to be).
// Anonymous-safe. Both of the endpoint's answers (200 and 401) are normal and `fetchAllauth` hands the 401 back as
// data, so a rejection here means a 5xx or a dead connection - never "nobody is signed in".
//
// `getAuthStatusQueryKey` is the shared key, so one request covers every guard on a page - and an answer from any
// other allauth endpoint reaches those guards too (see `#/auth/authChangeWatcher`).

// A minute is the longest this reading goes unchecked while nothing contradicts it. A 401 from anywhere in the API
// invalidates the query (again `#/auth/authChangeWatcher`), so an expiry shows up on the next request instead.
const AUTH_STATUS_STALE_TIME = 60 * 1000

export function useAuthStatus() {
  return useAllauthBrowserV1AuthSessionGet<AuthStatus>({
    query: {
      queryKey: getAuthStatusQueryKey(),
      select: getAuthStatus,
      staleTime: AUTH_STATUS_STALE_TIME,
      // `'always'`, not `true`: `true` skips a query still inside `staleTime`, hiding a sign-out from another tab
      refetchOnWindowFocus: 'always',
      // Overrides `onErrorDefaultHandler`, as each guard already has an answer for a session it could not check
      throwOnError: false,
    },
  })
}
