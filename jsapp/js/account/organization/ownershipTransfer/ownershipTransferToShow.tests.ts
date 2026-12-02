import * as chai from 'chai'
import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import { type OwnershipTransferToShowInput, getOwnershipTransferToShow } from './ownershipTransferToShow'

const ORG_ID = 'orgTPJXhV6Mvvx8CqUyTNk9s'

const transfer = (overrides: Partial<OrganizationOwnershipTransfer> = {}): OrganizationOwnershipTransfer => ({
  uid: 'poiPending',
  organization_id: ORG_ID,
  organization_name: 'Field Research Collective',
  sender: 'ada',
  sender_name: 'Ada Lovelace',
  sender_email: 'ada@kbtdev.org',
  recipient: 'grace',
  status: OrganizationOwnershipTransferStatusEnum.pending,
  billing_review_requested: false,
  created: '2026-11-20T10:00:00Z',
  modified: '2026-11-20T10:00:00Z',
  ...overrides,
})

/** Grace is signed in, with nothing in the URL or looked up - each case below states only the part it is about. */
const input = (overrides: Partial<OwnershipTransferToShowInput> = {}): OwnershipTransferToShowInput => ({
  urlIds: null,
  pendingTransfers: undefined,
  username: 'grace',
  dismissedTransferUid: null,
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

  it('keeps a closed transfer closed', () => {
    const ids = getOwnershipTransferToShow(
      input({ pendingTransfers: [transfer()], dismissedTransferUid: 'poiPending' }),
    )
    chai.expect(ids).to.equal(null)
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
      chai
        .expect(getOwnershipTransferToShow(input({ urlIds, dismissedTransferUid: 'poiFromLink' })))
        .to.deep.equal(urlIds)
    })
  })
})
