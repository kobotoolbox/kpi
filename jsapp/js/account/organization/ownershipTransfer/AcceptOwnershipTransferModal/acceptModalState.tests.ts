import * as chai from 'chai'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import { type AcceptModalInput, getAcceptModalState } from './acceptModalState'

const { pending, accepted, expired } = OrganizationOwnershipTransferStatusEnum

/** A pending transfer, loaded and not yet responded to - each case below states only the part it is about. */
const input = (overrides: Partial<AcceptModalInput> = {}): AcceptModalInput => ({
  isLoading: false,
  isLoadingError: false,
  fetchErrorStatus: null,
  transferStatus: pending,
  isSender: false,
  hasResponded: false,
  responseErrorStatus: null,
  isAccepted: false,
  isBillingReviewRequested: false,
  ...overrides,
})

describe('getAcceptModalState', () => {
  it('lets a pending transfer be responded to', () => {
    chai.expect(getAcceptModalState(input())).to.equal('pending')
  })

  it('shows loading during the first fetch', () => {
    chai.expect(getAcceptModalState(input({ isLoading: true, transferStatus: undefined }))).to.equal('loading')
  })

  it('shows nothing while there is no transfer and nothing in flight, e.g. while the query is disabled', () => {
    chai.expect(getAcceptModalState(input({ transferStatus: undefined }))).to.equal(null)
  })

  describe('loading the transfer', () => {
    // The API only returns a transfer to its sender and recipient
    it('treats a 404 as not reachable by this user', () => {
      const state = getAcceptModalState(
        input({ isLoadingError: true, fetchErrorStatus: 404, transferStatus: undefined }),
      )
      chai.expect(state).to.equal('inaccessible')
    })

    it('treats a 403 as not reachable by this user', () => {
      const state = getAcceptModalState(
        input({ isLoadingError: true, fetchErrorStatus: 403, transferStatus: undefined }),
      )
      chai.expect(state).to.equal('inaccessible')
    })

    it('offers a retry when the first fetch fails for another reason', () => {
      const state = getAcceptModalState(
        input({ isLoadingError: true, fetchErrorStatus: 500, transferStatus: undefined }),
      )
      chai.expect(state).to.equal('loadFailed')
    })

    it('offers a retry when the first fetch fails without a response, e.g. offline', () => {
      const state = getAcceptModalState(
        input({ isLoadingError: true, fetchErrorStatus: null, transferStatus: undefined }),
      )
      chai.expect(state).to.equal('loadFailed')
    })

    it('keeps the loaded transfer when a background refetch hits a server error', () => {
      chai.expect(getAcceptModalState(input({ fetchErrorStatus: 500 }))).to.equal('pending')
    })

    it('notices when a background refetch finds the transfer gone', () => {
      chai.expect(getAcceptModalState(input({ fetchErrorStatus: 404 }))).to.equal('inaccessible')
    })

    it('says a transfer that is no longer pending is unavailable', () => {
      chai.expect(getAcceptModalState(input({ transferStatus: expired }))).to.equal('unavailable')
    })
  })

  describe('opened by the sender', () => {
    // The API returns the transfer to its sender too, but only the recipient may respond
    it('says who the transfer is for, instead of offering a response', () => {
      chai.expect(getAcceptModalState(input({ isSender: true }))).to.equal('sentByCurrentUser')
    })

    it('still says a transfer that is no longer pending is unavailable', () => {
      chai.expect(getAcceptModalState(input({ isSender: true, transferStatus: expired }))).to.equal('unavailable')
    })
  })

  describe('responding to the transfer', () => {
    // Only the recipient may respond. The sender is told up front, so this is the fallback if that check missed.
    it('treats a 403 as not reachable by this user', () => {
      chai.expect(getAcceptModalState(input({ responseErrorStatus: 403 }))).to.equal('inaccessible')
    })

    // e.g. cancelled or expired meanwhile, or the sender is no longer the owner - the status may still say pending
    it('says the transfer is unavailable when the backend rejects the response', () => {
      chai.expect(getAcceptModalState(input({ responseErrorStatus: 400 }))).to.equal('unavailable')
    })

    it('says the transfer is unavailable when it is gone by the time of responding', () => {
      chai.expect(getAcceptModalState(input({ responseErrorStatus: 404 }))).to.equal('unavailable')
    })

    it('lets the user try again after a server error', () => {
      chai.expect(getAcceptModalState(input({ responseErrorStatus: 500 }))).to.equal('pending')
    })

    // The response's transfer lands in the cache before the parent closes the modal
    it('keeps the content steady after responding, even once the transfer is accepted', () => {
      const state = getAcceptModalState(input({ hasResponded: true, transferStatus: accepted }))
      chai.expect(state).to.equal('pending')
    })
  })

  describe('after accepting', () => {
    const accepting = { hasResponded: true, isAccepted: true, transferStatus: accepted }

    it('moves on to the billing review when the sender asked for one', () => {
      const state = getAcceptModalState(input({ ...accepting, isBillingReviewRequested: true }))
      chai.expect(state).to.equal('billingReview')
    })

    it('keeps the content steady while closing when no review was asked for', () => {
      chai.expect(getAcceptModalState(input(accepting))).to.equal('pending')
    })

    it('keeps the billing review over a failed background refetch', () => {
      const state = getAcceptModalState(input({ ...accepting, isBillingReviewRequested: true, fetchErrorStatus: 403 }))
      chai.expect(state).to.equal('billingReview')
    })
  })
})
