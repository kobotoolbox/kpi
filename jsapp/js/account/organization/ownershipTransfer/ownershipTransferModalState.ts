import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'

// What `OwnershipTransferModal` shows, kept apart from the component for testing purposes.

export type OwnershipTransferModalState =
  | 'loading'
  | 'inaccessible'
  | 'loadFailed'
  | 'unavailable'
  | 'sentByCurrentUser'
  | 'pending'
  | 'billingReview'

export interface OwnershipTransferModalInput {
  /** first fetch is in flight */
  isLoading: boolean
  /** first fetch failed, as opposed to a background refetch */
  isLoadingError: boolean
  /** HTTP status of the latest failed fetch, including background refetches, or `null` */
  fetchErrorStatus: number | null
  /** Status of the loaded transfer, `undefined` until there is one */
  transferStatus: OrganizationOwnershipTransferStatusEnum | undefined
  /** The current user sent the loaded transfer, so only the recipient can respond to it */
  isSender: boolean
  /** An accept or decline is in flight or went through */
  hasResponded: boolean
  /** HTTP status of the failed accept or decline, or `null` */
  responseErrorStatus: number | null
  /** The accept went through */
  isAccepted: boolean
  /** The sender asked for the new owner to review the team's billing details, and billing is on */
  isBillingReviewRequested: boolean
}

/** Returns `null` when there is nothing to show yet, e.g. while the query is disabled. */
export function getOwnershipTransferModalState({
  isLoading,
  isLoadingError,
  fetchErrorStatus,
  transferStatus,
  isSender,
  hasResponded,
  responseErrorStatus,
  isAccepted,
  isBillingReviewRequested,
}: OwnershipTransferModalInput): OwnershipTransferModalState | null {
  // The transfer is done at this point, so nothing about it, e.g. a failed background refetch, should replace this step
  if (isAccepted && isBillingReviewRequested) {
    return 'billingReview'
  }

  if (isLoading) {
    return 'loading'
  }

  // This user can't reach the transfer: the API won't return it (wrong account, deleted, bad link…), or refused the
  // response (only the recipient may respond - the sender is told up front, so this is the fallback if that check
  // missed, e.g. after switching accounts in another tab). Background refetches count too, so we notice if the
  // transfer disappears meanwhile.
  if (fetchErrorStatus === 403 || fetchErrorStatus === 404 || responseErrorStatus === 403) {
    return 'inaccessible'
  }

  // Loading failed for some other reason (network, server), so it may work on retry. Only the first fetch counts, so a
  // failed background refetch doesn't replace good data.
  if (isLoadingError) {
    return 'loadFailed'
  }

  if (transferStatus === undefined) {
    return null
  }

  // Once responded, the content stays put while the modal fades out, even if the transfer gets refetched with its new
  // status meanwhile.
  if (hasResponded) {
    return 'pending'
  }

  // The backend won't let this transfer go through anymore: validation failed (e.g. no longer pending, or the sender
  // is no longer the owner), or the transfer is gone. The transfer status doesn't always reflect that.
  const isRejected = responseErrorStatus === 400 || responseErrorStatus === 404
  if (transferStatus !== OrganizationOwnershipTransferStatusEnum.pending || isRejected) {
    return 'unavailable'
  }

  // The API returns the transfer to its sender too, but only the recipient may respond
  if (isSender) {
    return 'sentByCurrentUser'
  }

  return 'pending'
}
