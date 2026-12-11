import * as chai from 'chai'
import { type GateInput, getAnonymousGateDecision, getAuthGateDecision } from './authGate'
import { ANONYMOUS_AUTH_STATUS, type AuthStatus, getAuthStatus } from './authStatus'

const signedIn: AuthStatus = {
  ...ANONYMOUS_AUTH_STATUS,
  isAuthenticated: true,
  user: { id: 7, display: 'sallyride', username: 'sallyride', has_usable_password: true, has_validated_password: true },
}

/** allauth's answer to a sensitive request made too long after the last authentication */
const reauthenticationRequired = getAuthStatus({ status: 401, data: { meta: { is_authenticated: true } } })

/** Nobody signed in, nothing in flight - each case below states only the part it is about. */
const gateInput = (overrides: Partial<GateInput> = {}): GateInput => ({
  authStatus: undefined,
  isAuthStatusLoading: false,
  isAuthStatusCheckFailed: false,
  ...overrides,
})

describe('getAuthGateDecision', () => {
  it('turns a route down on the endpoint`s anonymous answer', () => {
    chai.expect(getAuthGateDecision(gateInput({ authStatus: ANONYMOUS_AUTH_STATUS }))).to.equal('redirect')
  })

  it('allows a route on the endpoint`s word alone', () => {
    chai.expect(getAuthGateDecision(gateInput({ authStatus: signedIn }))).to.equal('allow')
  })

  // The session behind the ask is real, so the screen that made the request handles it
  it('allows a route while allauth is asking for credentials again', () => {
    chai.expect(getAuthGateDecision(gateInput({ authStatus: reauthenticationRequired }))).to.equal('allow')
  })

  it('waits while the endpoint has not answered', () => {
    chai.expect(getAuthGateDecision(gateInput({ isAuthStatusLoading: true }))).to.equal('wait')
  })

  it('says the check failed rather than turning a route down over an unreachable endpoint', () => {
    chai.expect(getAuthGateDecision(gateInput({ isAuthStatusCheckFailed: true }))).to.equal('checkFailed')
  })

  it('turns a route down when nothing says there is a session and nothing is going to', () => {
    chai.expect(getAuthGateDecision(gateInput())).to.equal('redirect')
  })
})

describe('getAnonymousGateDecision', () => {
  it('shows the form to somebody with no session', () => {
    chai.expect(getAnonymousGateDecision({ authStatus: ANONYMOUS_AUTH_STATUS })).to.equal('allow')
  })

  it('sends somebody with a session on into the app', () => {
    chai.expect(getAnonymousGateDecision({ authStatus: signedIn })).to.equal('redirect')
  })

  it('shows the form before the endpoint has answered, even to a session it will turn away', () => {
    chai.expect(getAnonymousGateDecision({ authStatus: undefined })).to.equal('allow')
  })
})
