import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import {
  getOrganizationsOwnershipTransfersListQueryKey,
  useOrganizationsOwnershipTransfersList,
} from '#/api/react-query/user-team-organization-usage'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import { type OwnershipTransferInProgress, getOwnershipTransferInProgress } from './ownershipTransferInProgress'

const ACCEPTED_PARAMS = { status: OrganizationOwnershipTransferStatusEnum.accepted }
const IN_PROGRESS_PARAMS = { status: OrganizationOwnershipTransferStatusEnum.in_progress }

/**
 * The accepted ownership transfer of the user's team whose projects are still moving, if the user is its sender or
 * recipient.
 *
 * There's no polling: the move takes hours to days, and the lookup re-runs on mount and window focus. The cached
 * organization keeps `has_pending_ownership_transfer` until the next page load.
 */
export function useOwnershipTransferInProgress(username: string): OwnershipTransferInProgress | null {
  const [organization] = useOrganizationAssumed()

  // After accepting, the recipient is the owner and the sender an admin, and only they get results.
  const isEnabled =
    organization.is_mmo &&
    organization.has_pending_ownership_transfer &&
    (organization.request_user_role === MemberRoleEnum.owner || organization.request_user_role === MemberRoleEnum.admin)

  // The list filters by one status at a time. A team has at most one active transfer, so each has at most one result.
  const acceptedQuery = useOrganizationsOwnershipTransfersList(organization.id, ACCEPTED_PARAMS, {
    query: {
      queryKey: getOrganizationsOwnershipTransfersListQueryKey(organization.id, ACCEPTED_PARAMS),
      select: (response) => (response.status === 200 ? response.data.results : undefined),
      enabled: isEnabled,
      // Only a banner, so a failure isn't worth a toast
      throwOnError: () => false,
    },
  })
  const inProgressQuery = useOrganizationsOwnershipTransfersList(organization.id, IN_PROGRESS_PARAMS, {
    query: {
      queryKey: getOrganizationsOwnershipTransfersListQueryKey(organization.id, IN_PROGRESS_PARAMS),
      select: (response) => (response.status === 200 ? response.data.results : undefined),
      enabled: isEnabled,
      throwOnError: () => false,
    },
  })

  if (!isEnabled) {
    return null
  }
  return getOwnershipTransferInProgress([...(acceptedQuery.data ?? []), ...(inProgressQuery.data ?? [])], username)
}
