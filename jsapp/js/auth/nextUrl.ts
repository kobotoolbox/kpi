import { ROOT_URL } from '#/constants'
import { AUTH_ROUTES, ROUTES } from '#/router/routerConstants'

// Reading and writing `?next=` - where to go once authentication is out of the way.
//
// `next` can come from anywhere, so only this site is accepted: a route of this app, or any other page on this site,
// like OAuth2 consent or `/admin/`. Everything else falls back to the site root. This needs the backend to answer a
// signed-in user it turns away with a 403: sending them back to log in would loop.

/** Just the bits of `window.location` we use */
type Origin = Pick<Location, 'origin' | 'pathname'>

/** Whether a resolved `next` is a route of this app: routes resolve to paths, other pages to absolute URLs */
function isAppRoute(next: string): boolean {
  return next.startsWith('/')
}

/**
 * Django appends `next` with a plain URL parse, which leaves it outside the fragment, while KPI's own links put it
 * inside. Hence both `window.location.search` and the matched route's search.
 */
export function readNextParam(windowSearch: string, routeSearch: string): string | null {
  return new URLSearchParams(windowSearch).get('next') ?? new URLSearchParams(routeSearch).get('next')
}

/**
 * Returns the `next` route name, or the absolute URL of any other page on this site (preserving the original query
 * string and excluding any `#` hash), or `null` if it is off this site or the app root itself.
 */
export function resolveNextRoute(rawNext: string | null, origin: Origin): string | null {
  if (!rawNext) {
    return null
  }

  let url: URL
  try {
    url = new URL(rawNext, origin.origin)
  } catch {
    return null
  }

  // Catches every scheme with no origin of its own too - `javascript:` and `data:` both report `"null"` here. Worth
  // checking even though only the fragment is read below, since `https://evil.example/#/projects/home` carries one.
  if (url.origin !== origin.origin) {
    return null
  }

  // Any other path is a page outside the app. `/` counts as the app too, so this keeps working wherever `KPI_PREFIX`
  // puts it.
  if (url.pathname !== origin.pathname && url.pathname !== '/') {
    return `${url.origin}${url.pathname}${url.search}`
  }

  if (!url.hash.startsWith('#/')) {
    return null
  }
  const routePath = url.hash.slice(1)
  // Checked on the way in as well as out: `next` is attacker-writable, and one naming an authentication screen
  // would bounce somebody back where they came from.
  const [path] = routePath.split('?')
  return isAuthenticationScreen(path) ? null : routePath
}

/** Screens that exist only to send you onward, which is why `next` must never point at one */
export function isAuthenticationScreen(routePath: string): boolean {
  return routePath.startsWith(ROUTES.AUTH_ROOT)
}

/** `authRoute` carrying `currentRoute` as `next`, so getting back there afterwards is automatic */
export function getAuthRouteWithNext(authRoute: string, currentRoute: string | null): string {
  if (!currentRoute) {
    return authRoute
  }
  // The check wants the path alone, but the parameter keeps the query string: that is half of what made it the page.
  const [currentPath] = currentRoute.split('?')
  if (isAuthenticationScreen(currentPath)) {
    return authRoute
  }
  const params = new URLSearchParams({ next: isAppRoute(currentRoute) ? `/#${currentRoute}` : currentRoute })
  return `${authRoute}?${params}`
}

/** The login screen carrying `currentRoute` as `next` */
export function getLoginRouteWithNext(currentRoute: string | null): string {
  return getAuthRouteWithNext(AUTH_ROUTES.LOGIN, currentRoute)
}

/**
 * A resolved `next` as something to hand {@link goToPage}, falling back to the app root.
 *
 * Signing in needs the page load even when the destination is a route: `<App />` reads `/me/`, the permission
 * config and `/environment` at boot, and a route change refetches none of it.
 *
 * A route is built from {@link ROOT_URL}, so an instance served under `KPI_PREFIX` lands in its own app, not the bare
 * origin. Any other page is already absolute.
 *
 * @param appRootUrl for testing
 */
export function getUrlForNextRoute(next: string | null, appRootUrl = ROOT_URL): string {
  if (next === null) {
    return `${appRootUrl}/`
  }
  return isAppRoute(next) ? `${appRootUrl}/#${next}` : next
}

/** Just the bits of `window` leaving a page needs */
interface Navigable {
  location: Pick<Location, 'href' | 'assign' | 'reload'>
  history: Pick<History, 'pushState'>
}

/** The document an address names - everything in it but the fragment */
const documentUrl = (url: URL) => `${url.origin}${url.pathname}${url.search}`

/**
 * Leaves for `url` as a page load, or loads this page again when handed `null`.
 *
 * The load is the whole point - see {@link getUrlForNextRoute} - and a destination differing only by its fragment is
 * one the browser moves the address for without loading anything, hence asking for the load outright.
 *
 * @param browser for testing
 */
export function goToPage(url: string | null, { location, history }: Navigable = window): void {
  if (url === null) {
    location.reload()
    return
  }

  const here = new URL(location.href)
  const there = new URL(url, here)
  const isMoveWithinPage = there.hash !== '' && documentUrl(there) === documentUrl(here)

  if (isMoveWithinPage) {
    // Not `assign`: its `hashchange` would make the router render the destination with stale data before the reload
    history.pushState(null, '', url)
    location.reload()
    return
  }

  location.assign(url)
}
