import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'

// Which ownership transfer `AcceptOwnershipTransferModal` opens for, kept apart from the hook for testing purposes.

export interface OwnershipTransferIds {
  orgId: string
  transferUid: string
}

export interface OwnershipTransferToShowInput {
  /** From the request email's link, or `null` when the URL has none */
  urlIds: OwnershipTransferIds | null
  /** Pending transfers of the user's team, `undefined` when not looked up */
  pendingTransfers: OrganizationOwnershipTransfer[] | undefined
  /** `undefined` until the session has loaded */
  username: string | undefined
  /** The user closed the modal during this page load, whichever transfer it showed */
  isDismissed: boolean
}

export function getOwnershipTransferToShow({
  urlIds,
  pendingTransfers,
  username,
  isDismissed,
}: OwnershipTransferToShowInput): OwnershipTransferIds | null {
  // Following the link is asking for it, so it opens even after being closed
  if (urlIds) {
    return urlIds
  }

  // Any close counts, not only of this transfer: after closing an old link's transfer, opening the pending one in its
  // place would put "Accept transfer" right where "Close" was
  if (isDismissed) {
    return null
  }

  // The API also returns transfers the user sent, which only their recipient can respond to
  const transfer = pendingTransfers?.find(
    ({ status, recipient }) => status === OrganizationOwnershipTransferStatusEnum.pending && recipient === username,
  )
  return transfer ? { orgId: transfer.organization_id, transferUid: transfer.uid } : null
}
