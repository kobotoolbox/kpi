// Jest needs the mock defined before any imports, and `var` avoids the hoisting ReferenceError. We only mock `notify`
// - the handler imports nothing else from utils.
var mockedNotify: jest.Mock
jest.mock('#/utils', () => {
  mockedNotify = jest.fn()
  return { notify: mockedNotify }
})

import * as chai from 'chai'
import { ServerError } from './ServerError'
import { getFieldErrors, onErrorDefaultHandler } from './onErrorDefaultHandler'

/** Mirrors how `ServerError.new()` derives `detail`: a string body is one that failed `JSON.parse()`. */
function makeServerError(status: number, statusText: string, body: unknown) {
  const response = { status, statusText } as Response
  const detail = typeof body === 'object' && body !== null && 'detail' in body ? body.detail : undefined
  return new ServerError(response, detail, body)
}

/** Shortened, but structurally what Django serves for a 500 in production. */
const DJANGO_500_PAGE =
  '<!DOCTYPE html><html><head><title>KoboToolbox</title></head>' +
  '<body><h1>Server error (500)</h1>Something went wrong.</body></html>'

/** The handler's mutation overload takes (error, variables, context). */
function handleAsMutation(error: any) {
  onErrorDefaultHandler(error, undefined, undefined)
}

describe('onErrorDefaultHandler', () => {
  beforeEach(() => {
    jest.clearAllMocks()
  })

  it("displays backend's `detail` verbatim", () => {
    handleAsMutation(makeServerError(400, 'Bad Request', { detail: 'Invitation cannot be resent' }))

    chai.expect(mockedNotify.mock.calls.length).to.equal(1)
    chai.expect(mockedNotify.mock.calls[0][0]).to.equal('Invitation cannot be resent')
    chai.expect(mockedNotify.mock.calls[0][1]).to.equal('error')
    chai.expect(mockedNotify.mock.calls[0][2]).to.deep.equal({ id: 'Invitation cannot be resent' })
  })

  // Regression guard for DEV-1218: stringifying a field-keyed body surfaced a bare "400 Bad Request". It used to fall
  // back to the generic message; now `flattenErrorBody` reads it, which is fine as long as the status stays out.
  it('displays a field-keyed body rather than the HTTP status', () => {
    handleAsMutation(makeServerError(400, 'Bad Request', { status: ['Invitation cannot be resent'] }))

    chai.expect(mockedNotify.mock.calls[0][0]).to.equal('status: Invitation cannot be resent')
    chai.expect(mockedNotify.mock.calls[0][0]).to.not.contain('400')
    chai.expect(mockedNotify.mock.calls[0][2]).to.deep.equal({ id: 'status: Invitation cannot be resent' })
  })

  // Backend owns error content, and some endpoints answer a 5xx with copy meant for the user - `export_task.py` returns
  // a 503 telling you when to retry. JSON is the tell: only a real view produces it, Django's own pages never do.
  it("displays a backend message that arrived with a 5xx, when it's structured", () => {
    handleAsMutation(
      makeServerError(503, 'Service Unavailable', { error: 'Another export is already in progress. Retry in 8s' }),
    )

    chai.expect(mockedNotify.mock.calls[0][0]).to.equal('Another export is already in progress. Retry in 8s')
  })

  // A body that failed `JSON.parse()` lands in `parsedResponse` as raw text, and used to be displayed verbatim - a
  // whole error page inside a toast.
  it('replaces a non-JSON body with a generic message, but keeps it in the console', () => {
    handleAsMutation(makeServerError(500, 'Internal Server Error', DJANGO_500_PAGE))
    chai.expect(mockedNotify.mock.calls[0][0]).to.equal('An error occurred')
    // 4th argument of notify() is the console-only message.
    chai.expect(mockedNotify.mock.calls[0][3]).to.contain('Server error (500)')

    // We ask for JSON, so a 500 usually arrives as a traceback with no markup in it.
    jest.clearAllMocks()
    handleAsMutation(
      makeServerError(500, 'Internal Server Error', 'Internal Server Error: /api/v2/assets/\nTraceback (most recent'),
    )
    chai.expect(mockedNotify.mock.calls[0][0]).to.equal('An error occurred')
  })

  it('falls back to a generic message when the response has no body', () => {
    handleAsMutation(makeServerError(500, 'Internal Server Error', undefined))

    chai.expect(mockedNotify.mock.calls[0][0]).to.equal('An error occurred')
    chai.expect(mockedNotify.mock.calls[0][0]).to.not.contain('500')
    chai.expect(mockedNotify.mock.calls[0][2]).to.deep.equal({ id: 'An error occurred' })
    chai.expect(mockedNotify.mock.calls[0][3]).to.contain('500 Internal Server Error')
  })

  it('stays silent when the user aborted the request', () => {
    handleAsMutation(new DOMException('The user aborted a request.', 'AbortError'))

    chai.expect(mockedNotify.mock.calls.length).to.equal(0)
  })

  it('same message gives the same id', () => {
    handleAsMutation(makeServerError(500, 'Internal Server Error', { detail: 'An unexpected error occurred' }))
    handleAsMutation(makeServerError(500, 'Internal Server Error', { detail: 'An unexpected error occurred' }))

    const [first, second] = mockedNotify.mock.calls.map((call) => call[2]?.id)

    chai.expect(first).to.be.a('string')
    chai.expect(second).to.equal(first)
  })

  it('different messages give different ids', () => {
    handleAsMutation(makeServerError(500, 'Internal Server Error', { detail: 'An unexpected error occurred' }))
    handleAsMutation(
      makeServerError(500, 'Internal Server Error', { detail: 'The server was unable to complete your request.' }),
    )

    const [first, second] = mockedNotify.mock.calls.map((call) => call[2]?.id)

    chai.expect(first).to.be.a('string')
    chai.expect(second).to.not.equal(first)
  })

  it.each([
    ['a network failure', new TypeError('Failed to fetch'), 'Failed to fetch'],
    ['a blocked permission', new DOMException('Denied', 'NotAllowedError'), 'Denied'],
    ['an unrecognised DOMException', new DOMException('Blocked', 'SecurityError'), 'Blocked'],
  ])('passes the message as id for %s', (_label, error, message) => {
    handleAsMutation(error)

    chai.expect(mockedNotify.mock.calls[0][2]).to.deep.equal({ id: message })
  })
})

describe('getFieldErrors', () => {
  it('reads the messages DRF filed under the field', () => {
    const error = makeServerError(400, 'Bad Request', { email: ['Enter a valid email address.'] })

    chai.expect(getFieldErrors(error, 'email')).to.deep.equal(['Enter a valid email address.'])
  })

  it('reads a single message that came through unwrapped', () => {
    const error = makeServerError(400, 'Bad Request', { email: 'This action is not allowed.' })

    chai.expect(getFieldErrors(error, 'email')).to.deep.equal(['This action is not allowed.'])
  })

  it('finds nothing in a body with no entry for the field', () => {
    const forbidden = makeServerError(403, 'Forbidden', { detail: 'Re-authentication is required for this action.' })
    const errorPage = makeServerError(500, 'Internal Server Error', DJANGO_500_PAGE)

    chai.expect(getFieldErrors(forbidden, 'email')).to.deep.equal([])
    chai.expect(getFieldErrors(errorPage, 'email')).to.deep.equal([])
    chai.expect(getFieldErrors(new TypeError('Failed to fetch'), 'email')).to.deep.equal([])
  })

  it('drops entries that are not messages', () => {
    const error = makeServerError(400, 'Bad Request', { email: [{ code: 'invalid' }, 'Enter a valid email address.'] })

    chai.expect(getFieldErrors(error, 'email')).to.deep.equal(['Enter a valid email address.'])
  })
})
