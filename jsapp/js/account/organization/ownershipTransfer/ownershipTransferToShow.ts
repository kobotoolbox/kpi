import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'

// Which ownership transfer `OwnershipTransferModal` opens for, kept apart from the hook for testing purposes.

export interface OwnershipTransferIds {
  orgId: string
  transferUid: string
}

export interface OwnershipTransferToShowInput {
  /** From the request email's link, or `null` when the URL has none */
  urlIds: OwnershipTransferIds | null
  /** Pending transfers of the user's team, `undefined` when not looked up */
  pendingTransfers: OrganizationOwnershipTransfer[] | undefined
  /** `undefined` until the profile has loaded */
  username: string | undefined
  /** The transfer the user closed during this page load, if any */
  dismissedTransferUid: string | null
}

export function getOwnershipTransferToShow({
  urlIds,
  pendingTransfers,
  username,
  dismissedTransferUid,
}: OwnershipTransferToShowInput): OwnershipTransferIds | null {
  // Following the link is asking for it, so it opens even after being closed
  if (urlIds) {
    return urlIds
  }

  // The API also returns transfers the user sent, which only their recipient can respond to
  const transfer = pendingTransfers?.find(
    ({ status, recipient, uid }) =>
      status === OrganizationOwnershipTransferStatusEnum.pending &&
      recipient === username &&
      uid !== dismissedTransferUid,
  )
  return transfer ? { orgId: transfer.organization_id, transferUid: transfer.uid } : null
}
