import * as chai from 'chai'
import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import { getOrganizationsOwnershipTransfersRetrieveResponseMock } from '#/api/react-query/user-team-organization-usage/msw'
import { type OwnershipTransferToShowInput, getOwnershipTransferToShow } from './ownershipTransferToShow'

const ORG_ID = 'orgTPJXhV6Mvvx8CqUyTNk9s'

/** A pending transfer sent to Grace, with the fields the cases below don't depend on left to the mock. */
const transfer = (overrides: Partial<OrganizationOwnershipTransfer> = {}): OrganizationOwnershipTransfer =>
  getOrganizationsOwnershipTransfersRetrieveResponseMock({
    uid: 'poiPending',
    organization_id: ORG_ID,
    recipient: 'grace',
    status: OrganizationOwnershipTransferStatusEnum.pending,
    ...overrides,
  })

/** Grace is signed in, with nothing in the URL or looked up - each case below states only the part it is about. */
const input = (overrides: Partial<OwnershipTransferToShowInput> = {}): OwnershipTransferToShowInput => ({
  urlIds: null,
  pendingTransfers: undefined,
  username: 'grace',
  isDismissed: false,
  ...overrides,
})

describe('getOwnershipTransferToShow', () => {
  it('shows nothing without a link or a pending transfer', () => {
    chai.expect(getOwnershipTransferToShow(input())).to.equal(null)
  })

  it('shows a pending transfer sent to the user', () => {
    const ids = getOwnershipTransferToShow(input({ pendingTransfers: [transfer()] }))
    chai.expect(ids).to.deep.equal({ orgId: ORG_ID, transferUid: 'poiPending' })
  })

  it('skips a transfer the user sent, as only its recipient can respond', () => {
    const pendingTransfers = [transfer({ sender: 'grace', recipient: 'ada' })]
    chai.expect(getOwnershipTransferToShow(input({ pendingTransfers }))).to.equal(null)
  })

  it('skips a transfer that is no longer pending', () => {
    const pendingTransfers = [transfer({ status: OrganizationOwnershipTransferStatusEnum.accepted })]
    chai.expect(getOwnershipTransferToShow(input({ pendingTransfers }))).to.equal(null)
  })

  // Covers closing the modal opened by an old link too, e.g. for a request that was cancelled and sent again
  it('keeps the pending transfer closed once the modal was closed', () => {
    chai.expect(getOwnershipTransferToShow(input({ pendingTransfers: [transfer()], isDismissed: true }))).to.equal(null)
  })

  it('waits for the profile before matching the recipient', () => {
    chai
      .expect(getOwnershipTransferToShow(input({ pendingTransfers: [transfer()], username: undefined })))
      .to.equal(null)
  })

  describe('with the link from the request email', () => {
    const urlIds = { orgId: ORG_ID, transferUid: 'poiFromLink' }

    it('shows the linked transfer over a looked up one', () => {
      chai.expect(getOwnershipTransferToShow(input({ urlIds, pendingTransfers: [transfer()] }))).to.deep.equal(urlIds)
    })

    // Following the link is asking for it
    it('shows the linked transfer even after it was closed', () => {
      chai.expect(getOwnershipTransferToShow(input({ urlIds, isDismissed: true }))).to.deep.equal(urlIds)
    })
  })
})
