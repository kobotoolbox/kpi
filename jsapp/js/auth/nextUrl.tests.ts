import * as chai from 'chai'
import { ACCOUNT_ROUTES } from '#/account/routes.constants'
import { AUTH_ROUTES } from '#/router/routerConstants'
import {
  getAuthRouteWithNext,
  getLoginRouteWithNext,
  getUrlForNextRoute,
  goToPage,
  readNextParam,
  resolveNextRoute,
  shouldFollowNextWithSession,
} from './nextUrl'

const origin = { origin: 'https://kf.kobotoolbox.org', pathname: '/' }
const prefixedOrigin = { origin: 'https://kf.kobotoolbox.org', pathname: '/kpi/' }

/** Where django-oauth-toolkit's login redirect points `next` */
const OAUTH_CONSENT = '/o/authorize/?client_id=abc&response_type=code'
const OAUTH_CONSENT_URL = `https://kf.kobotoolbox.org${OAUTH_CONSENT}`

/** `ROOT_URL` on a plain instance, and behind `KPI_PREFIX`. */
const UNPREFIXED_ROOT = 'https://kf.example.org'
const PREFIXED_ROOT = 'https://kf.example.org/kpi'

describe('readNextParam', () => {
  it('reads what the server appended, which lands outside the fragment', () => {
    chai.expect(readNextParam('?next=%2Fadmin%2F', '')).to.equal('/admin/')
  })

  it('reads what a route of ours wrote, which lands inside the fragment', () => {
    chai.expect(readNextParam('', '?next=%2F%23%2Fprojects%2Fhome')).to.equal('/#/projects/home')
  })

  it('prefers the one the server appended, since that is how the browser got here', () => {
    chai.expect(readNextParam('?next=%2Fadmin%2F', '?next=%2F%23%2Fprojects%2Fhome')).to.equal('/admin/')
  })

  it('answers nothing when neither has one', () => {
    chai.expect(readNextParam('', '')).to.equal(null)
    chai.expect(readNextParam('?foo=bar', '?baz=qux')).to.equal(null)
  })
})

describe('resolveNextRoute', () => {
  it('answers nothing when there is nothing to go to', () => {
    chai.expect(resolveNextRoute(null, origin)).to.equal(null)
    chai.expect(resolveNextRoute('', origin)).to.equal(null)
  })

  it('reads a hash route of ours', () => {
    chai.expect(resolveNextRoute('/#/projects/home', origin)).to.equal('/projects/home')
  })

  it('keeps the query string that lives inside the fragment', () => {
    chai.expect(resolveNextRoute('/#/forms/aXyZ/data/table?page=3', origin)).to.equal('/forms/aXyZ/data/table?page=3')
  })

  it('reads a hash route on a prefixed deployment', () => {
    chai.expect(resolveNextRoute('/kpi/#/projects/home', prefixedOrigin)).to.equal('/projects/home')
  })

  it('reads a Django page as an absolute URL, keeping its query string', () => {
    chai.expect(resolveNextRoute(OAUTH_CONSENT, origin)).to.equal(OAUTH_CONSENT_URL)
    chai.expect(resolveNextRoute(OAUTH_CONSENT_URL, origin)).to.equal(OAUTH_CONSENT_URL)
    chai
      .expect(resolveNextRoute('/admin/login/?next=/admin/', origin))
      .to.equal('https://kf.kobotoolbox.org/admin/login/?next=/admin/')
  })

  it('reads a Django page on a prefixed deployment, prefix and all', () => {
    chai
      .expect(resolveNextRoute(`/kpi${OAUTH_CONSENT}`, prefixedOrigin))
      .to.equal(`https://kf.kobotoolbox.org/kpi${OAUTH_CONSENT}`)
  })

  it('reads a hash route under a Django page as that page, without the fragment', () => {
    chai
      .expect(resolveNextRoute('/admin/auth/user/#/projects/home', origin))
      .to.equal('https://kf.kobotoolbox.org/admin/auth/user/')
  })

  it('answers nothing for the app root without a route, which is the fallback anyway', () => {
    chai.expect(resolveNextRoute('/', origin)).to.equal(null)
    chai.expect(resolveNextRoute('/?foo=bar', origin)).to.equal(null)
  })

  it('refuses a destination that is an authentication screen itself', () => {
    chai.expect(resolveNextRoute(`/#${AUTH_ROUTES.LOGIN}`, origin)).to.equal(null)
    chai.expect(resolveNextRoute(`/#${AUTH_ROUTES.SIGNUP}?next=%2F%23%2F`, origin)).to.equal(null)
  })

  it('reads an account settings page, which is not an authentication screen', () => {
    chai.expect(resolveNextRoute(`/#${ACCOUNT_ROUTES.SECURITY}`, origin)).to.equal(ACCOUNT_ROUTES.SECURITY)
  })

  it('refuses another origin, so the login screen cannot bounce anybody off it', () => {
    chai.expect(resolveNextRoute('https://evil.example/phish', origin)).to.equal(null)
  })

  it('refuses another origin even when it carries a convincing hash route', () => {
    chai.expect(resolveNextRoute('https://evil.example/#/projects/home', origin)).to.equal(null)
  })

  it('refuses a protocol-relative URL, which reads as a path but is not one', () => {
    chai.expect(resolveNextRoute('//evil.example/phish', origin)).to.equal(null)
  })

  it('refuses a scheme with no origin of its own', () => {
    chai.expect(resolveNextRoute('javascript:alert(document.cookie)', origin)).to.equal(null)
    chai.expect(resolveNextRoute('data:text/html,<script>alert(1)</script>', origin)).to.equal(null)
  })

  it('refuses a same-origin URL dressed up with credentials for another host', () => {
    chai.expect(resolveNextRoute('https://kf.kobotoolbox.org@evil.example/phish', origin)).to.equal(null)
  })

  it('refuses something that is not a URL at all', () => {
    chai.expect(resolveNextRoute('http://', origin)).to.equal(null)
  })
})

describe('getUrlForNextRoute', () => {
  it('sends a route back through the fragment, since the app has to boot either way', () => {
    chai
      .expect(getUrlForNextRoute('/projects/home', UNPREFIXED_ROOT))
      .to.equal('https://kf.example.org/#/projects/home')
  })

  it('falls back to the app root, which is what signing in has always done', () => {
    chai.expect(getUrlForNextRoute(null, UNPREFIXED_ROOT)).to.equal('https://kf.example.org/')
  })

  it('keeps the deployment prefix, which a root-relative URL would drop', () => {
    chai
      .expect(getUrlForNextRoute('/projects/home', PREFIXED_ROOT))
      .to.equal('https://kf.example.org/kpi/#/projects/home')
    chai.expect(getUrlForNextRoute(null, PREFIXED_ROOT)).to.equal('https://kf.example.org/kpi/')
  })

  it('leaves for a Django page as it is', () => {
    chai.expect(getUrlForNextRoute(OAUTH_CONSENT_URL, PREFIXED_ROOT)).to.equal(OAUTH_CONSENT_URL)
  })
})

describe('goToPage', () => {
  /** Stands in for `window.location`, which jsdom refuses to navigate */
  const browserAt = (href: string) => ({
    location: { href, assign: jest.fn(), reload: jest.fn() },
    history: { pushState: jest.fn() },
  })

  // `ROOT_URL` is a path, so a `next` destination differs from the login screen by its fragment alone.
  it('asks for the load itself when the destination is another route of this same page', () => {
    const browser = browserAt('https://kf.example.org/#/auth/login?next=%2F%23%2Fprojects%2Fhome')

    goToPage('/#/projects/home', browser)

    chai.expect(browser.history.pushState.mock.calls).to.deep.equal([[null, '', '/#/projects/home']])
    chai.expect(browser.location.reload.mock.calls).to.deep.equal([[]])
    chai.expect(browser.location.assign.mock.calls).to.deep.equal([])
  })

  it('does the same under a deployment prefix', () => {
    const browser = browserAt('https://kf.example.org/kpi/#/auth/login')

    goToPage('/kpi/#/projects/home', browser)

    chai.expect(browser.history.pushState.mock.calls).to.deep.equal([[null, '', '/kpi/#/projects/home']])
    chai.expect(browser.location.reload.mock.calls).to.deep.equal([[]])
  })

  // A second one here would cancel the load the browser is already starting.
  it('asks for no load of its own when leaving for a page with no fragment', () => {
    const browser = browserAt('https://kf.example.org/#/auth/login')

    goToPage(getUrlForNextRoute(null, UNPREFIXED_ROOT), browser)

    chai.expect(browser.location.assign.mock.calls).to.deep.equal([['https://kf.example.org/']])
    chai.expect(browser.location.reload.mock.calls).to.deep.equal([])
  })

  it('loads this page again when handed nothing, which is a session that arrived from another tab', () => {
    const browser = browserAt('https://kf.example.org/#/projects/home')

    goToPage(null, browser)

    chai.expect(browser.location.reload.mock.calls).to.deep.equal([[]])
    chai.expect(browser.location.assign.mock.calls).to.deep.equal([])
  })
})

describe('getAuthRouteWithNext', () => {
  it('carries `next` to any authentication screen, not just login', () => {
    chai
      .expect(getAuthRouteWithNext(AUTH_ROUTES.RESET_PASSWORD, '/projects/home'))
      .to.equal(`${AUTH_ROUTES.RESET_PASSWORD}?next=%2F%23%2Fprojects%2Fhome`)
  })

  it('carries nothing when there is nowhere to come back to', () => {
    chai.expect(getAuthRouteWithNext(AUTH_ROUTES.RESET_PASSWORD, null)).to.equal(AUTH_ROUTES.RESET_PASSWORD)
  })

  it('carries a Django page outside the fragment', () => {
    chai
      .expect(getAuthRouteWithNext(AUTH_ROUTES.RESET_PASSWORD, OAUTH_CONSENT_URL))
      .to.equal(
        `${AUTH_ROUTES.RESET_PASSWORD}?next=https%3A%2F%2Fkf.kobotoolbox.org%2Fo%2Fauthorize%2F%3Fclient_id%3Dabc%26response_type%3Dcode`,
      )
  })
})

describe('getLoginRouteWithNext', () => {
  it('carries where we are, written the way the server-rendered login page also understands', () => {
    chai.expect(getLoginRouteWithNext('/projects/home')).to.equal(`${AUTH_ROUTES.LOGIN}?next=%2F%23%2Fprojects%2Fhome`)
  })

  it('carries the query string too, since that is half of what made it that page', () => {
    chai
      .expect(getLoginRouteWithNext('/forms/aXyZ/data/table?page=3'))
      .to.equal(`${AUTH_ROUTES.LOGIN}?next=%2F%23%2Fforms%2FaXyZ%2Fdata%2Ftable%3Fpage%3D3`)
  })

  it('carries nothing when there is nowhere to come back to', () => {
    chai.expect(getLoginRouteWithNext(null)).to.equal(AUTH_ROUTES.LOGIN)
    chai.expect(getLoginRouteWithNext('')).to.equal(AUTH_ROUTES.LOGIN)
  })

  it('never points back at an authentication screen, the login screen included', () => {
    chai.expect(getLoginRouteWithNext(AUTH_ROUTES.LOGIN)).to.equal(AUTH_ROUTES.LOGIN)
    chai.expect(getLoginRouteWithNext(AUTH_ROUTES.SIGNUP)).to.equal(AUTH_ROUTES.LOGIN)
  })

  it('carries an account settings page, which is not an authentication screen', () => {
    chai
      .expect(getLoginRouteWithNext(ACCOUNT_ROUTES.SECURITY))
      .to.equal(`${AUTH_ROUTES.LOGIN}?next=%2F%23%2Faccount%2Fsecurity`)
  })
})

describe('shouldFollowNextWithSession', () => {
  /** Stands in for `sessionStorage` */
  function storageStub() {
    const items = new Map<string, string>()
    return {
      getItem: (key: string) => items.get(key) ?? null,
      setItem: (key: string, value: string) => {
        items.set(key, value)
      },
    }
  }

  it('follows a route every time, since a route never sends a session back here', () => {
    const storage = storageStub()

    chai.expect(shouldFollowNextWithSession('/projects/home', storage)).to.equal(true)
    chai.expect(shouldFollowNextWithSession('/projects/home', storage)).to.equal(true)
  })

  it('follows a Django page once, since coming back means it turned the session away', () => {
    const storage = storageStub()

    chai.expect(shouldFollowNextWithSession(OAUTH_CONSENT_URL, storage)).to.equal(true)
    chai.expect(shouldFollowNextWithSession(OAUTH_CONSENT_URL, storage)).to.equal(false)
  })

  it('follows a Django page again once another one came in between', () => {
    const storage = storageStub()

    shouldFollowNextWithSession(OAUTH_CONSENT_URL, storage)
    shouldFollowNextWithSession('https://kf.kobotoolbox.org/admin/', storage)

    chai.expect(shouldFollowNextWithSession(OAUTH_CONSENT_URL, storage)).to.equal(true)
  })
})
