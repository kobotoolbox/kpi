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
  it('finds nothing in an empty list', () => {
    chai.expect(getOwnershipTransferInProgress([], 'grace')).to.equal(null)
  })

  it('skips a pending transfer, as the sender is still the owner', () => {
    const pending = transfer({ status: OrganizationOwnershipTransferStatusEnum.pending })
    chai.expect(getOwnershipTransferInProgress([pending], 'grace')).to.equal(null)
    chai.expect(getOwnershipTransferInProgress([pending], 'ada')).to.equal(null)
  })

  it('skips a transfer that has ended, so the banner clears', () => {
    // Includes a failed one: there's nothing the users can do about it, so it clears like a complete one.
    const ended = [
      OrganizationOwnershipTransferStatusEnum.complete,
      OrganizationOwnershipTransferStatusEnum.failed,
      OrganizationOwnershipTransferStatusEnum.declined,
      OrganizationOwnershipTransferStatusEnum.cancelled,
      OrganizationOwnershipTransferStatusEnum.expired,
    ].map((status) => transfer({ status }))
    chai.expect(getOwnershipTransferInProgress(ended, 'grace')).to.equal(null)
  })

  it('finds the transfer in progress among earlier ones', () => {
    const inProgress = transfer({ uid: 'poiInProgress', status: OrganizationOwnershipTransferStatusEnum.in_progress })
    const earlier = [
      transfer({ uid: 'poiCancelled', status: OrganizationOwnershipTransferStatusEnum.cancelled }),
      transfer({ uid: 'poiComplete', status: OrganizationOwnershipTransferStatusEnum.complete }),
    ]
    chai
      .expect(getOwnershipTransferInProgress([...earlier, inProgress], 'grace'))
      .to.deep.equal({ transfer: inProgress, isRecipient: true })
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
