import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import {
  getOrganizationsOwnershipTransfersListQueryKey,
  useOrganizationsOwnershipTransfersList,
} from '#/api/react-query/user-team-organization-usage'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import { type OwnershipTransferInProgress, getOwnershipTransferInProgress } from './ownershipTransferInProgress'

// Params also end the query key with an object, which is what `invalidatePaginatedList` needs to refetch it on accept.
const LIST_PARAMS = { limit: 100 }

/**
 * The accepted ownership transfer of the user's team whose projects are still moving, if the user is its sender or
 * recipient.
 *
 * There's no polling: the move takes hours to days, and the lookup re-runs on mount and window focus. After the move
 * finishes, the cached organization keeps `has_pending_ownership_transfer` until the next page load.
 */
export function useOwnershipTransferInProgress(username: string): OwnershipTransferInProgress | null {
  const [organization] = useOrganizationAssumed()

  // After accepting, the recipient is the owner and the sender an admin, and only they get results.
  const isEnabled =
    organization.is_mmo &&
    organization.has_pending_ownership_transfer &&
    (organization.request_user_role === MemberRoleEnum.owner || organization.request_user_role === MemberRoleEnum.admin)

  // Unfiltered, as the list takes one status at a time. Only transfers the user sent or received, so they fit in one page.
  const transfersQuery = useOrganizationsOwnershipTransfersList(organization.id, LIST_PARAMS, {
    query: {
      queryKey: getOrganizationsOwnershipTransfersListQueryKey(organization.id, LIST_PARAMS),
      select: (response) => (response.status === 200 ? response.data.results : undefined),
      enabled: isEnabled,
      // Only a banner, so a failure isn't worth a toast
      throwOnError: () => false,
    },
  })

  if (!isEnabled) {
    return null
  }
  return getOwnershipTransferInProgress(transfersQuery.data ?? [], username)
}
