import * as chai from 'chai'
import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import { getOrganizationsOwnershipTransfersRetrieveResponseMock } from '#/api/react-query/user-team-organization-usage/msw'
import { getOwnershipTransferInProgress } from './ownershipTransferInProgress'

/** Ada's team, accepted by Grace, with the fields the cases below don't depend on left to the mock. */
const transfer = (overrides: Partial<OrganizationOwnershipTransfer> = {}): OrganizationOwnershipTransfer =>
  getOrganizationsOwnershipTransfersRetrieveResponseMock({
    uid: 'poiAccepted',
    sender: 'ada',
    recipient: 'grace',
    status: OrganizationOwnershipTransferStatusEnum.accepted,
    ...overrides,
  })

describe('getOwnershipTransferInProgress', () => {
  it('is nothing when no transfer is in progress', () => {
    // Includes a failed one: it drops out of the lookup like a complete one, so the banner just clears.
    chai.expect(getOwnershipTransferInProgress([], 'grace')).to.equal(null)
  })

  it('finds the transfer the user accepted, as its recipient', () => {
    const accepted = transfer()
    chai
      .expect(getOwnershipTransferInProgress([accepted], 'grace'))
      .to.deep.equal({ transfer: accepted, isRecipient: true })
  })

  it('finds the transfer the user sent, as its sender', () => {
    const accepted = transfer()
    chai
      .expect(getOwnershipTransferInProgress([accepted], 'ada'))
      .to.deep.equal({ transfer: accepted, isRecipient: false })
  })

  it('finds a transfer whose projects are moving the same way as an accepted one', () => {
    const inProgress = transfer({ status: OrganizationOwnershipTransferStatusEnum.in_progress })
    chai
      .expect(getOwnershipTransferInProgress([inProgress], 'grace'))
      .to.deep.equal({ transfer: inProgress, isRecipient: true })
  })

  it('skips a transfer between other members', () => {
    chai.expect(getOwnershipTransferInProgress([transfer()], 'alan')).to.equal(null)
  })
})
