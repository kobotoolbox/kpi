import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'

export interface OwnershipTransferInProgress {
  transfer: OrganizationOwnershipTransfer
  /** Whether the user is the new owner, rather than the previous one */
  isRecipient: boolean
}

/** The owner has already changed, and the team's projects are moving. */
const IN_PROGRESS_STATUSES: readonly OrganizationOwnershipTransferStatusEnum[] = [
  OrganizationOwnershipTransferStatusEnum.accepted,
  OrganizationOwnershipTransferStatusEnum.in_progress,
]

/**
 * The accepted transfer whose projects are still moving, from the user's side.
 *
 * @param transfers the user's team's transfers that the user sent or received, of any status
 */
export function getOwnershipTransferInProgress(
  transfers: OrganizationOwnershipTransfer[],
  username: string,
): OwnershipTransferInProgress | null {
  for (const transfer of transfers) {
    if (!IN_PROGRESS_STATUSES.includes(transfer.status)) {
      continue
    }
    if (transfer.recipient === username) {
      return { transfer, isRecipient: true }
    }
    if (transfer.sender === username) {
      return { transfer, isRecipient: false }
    }
  }
  return null
}
