import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'

export interface OwnershipTransferInProgress {
  transfer: OrganizationOwnershipTransfer
  /** Whether the user is the new owner, rather than the previous one */
  isRecipient: boolean
}

/**
 * The accepted transfer whose projects are still moving, from the user's side.
 *
 * @param transfersInProgress accepted and in-progress transfers of the user's team
 */
export function getOwnershipTransferInProgress(
  transfersInProgress: OrganizationOwnershipTransfer[],
  username: string,
): OwnershipTransferInProgress | null {
  for (const transfer of transfersInProgress) {
    if (transfer.recipient === username) {
      return { transfer, isRecipient: true }
    }
    if (transfer.sender === username) {
      return { transfer, isRecipient: false }
    }
  }
  return null
}
