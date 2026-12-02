import { useReducer, useState } from 'react'
import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import {
  getOrganizationsOwnershipTransfersListQueryKey,
  useOrganizationsOwnershipTransfersList,
} from '#/api/react-query/user-team-organization-usage'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import { useProfile } from '#/stores/useProfile'
import { type OwnershipTransferIds, getOwnershipTransferToShow } from './ownershipTransferToShow'
import { useOwnershipTransferParams } from './useOwnershipTransferParams'

const PENDING_PARAMS = { status: 'pending' }

/**
 * The transfer the user closed during this page load. Kept outside React, as the route showing the modal remounts on
 * every navigation, and there can only be one: a team allows one pending transfer, and a user belongs to one team.
 */
let dismissedTransferUid: string | null = null

/**
 * Which ownership transfer to show the accept modal for: the one linked from the request email, or else a pending one
 * sent to the user, until they close it for this page load.
 *
 * `isOpen` follows that, but the ids stick around after closing, so the modal keeps its content while it fades out.
 */
export function useOwnershipTransferToShow() {
  const urlParams = useOwnershipTransferParams()
  const [organization] = useOrganizationAssumed()
  // TODO: DEV-1868 read this from `useAuthStatus` once the auth redesign flag is gone - with it off, that query never runs
  const profile = useProfile()
  const [, rerender] = useReducer((count: number) => count + 1, 0)

  // Only an admin can be a recipient, and the organization already says whether a transfer is pending, so most users
  // never send this request.
  const pendingTransfersQuery = useOrganizationsOwnershipTransfersList(organization.id, PENDING_PARAMS, {
    query: {
      queryKey: getOrganizationsOwnershipTransfersListQueryKey(organization.id, PENDING_PARAMS),
      select: (response) => (response.status === 200 ? response.data.results : undefined),
      enabled:
        organization.is_mmo &&
        organization.request_user_role === MemberRoleEnum.admin &&
        organization.has_pending_ownership_transfer,
      // Once per page load.
      staleTime: Number.POSITIVE_INFINITY,
      // It's only a nudge, the email link still works, so a failure isn't worth a toast
      throwOnError: () => false,
    },
  })

  const idsToShow = getOwnershipTransferToShow({
    urlIds: urlParams.ids,
    pendingTransfers: pendingTransfersQuery.data,
    username: profile.currentLoggedAccount?.username,
    dismissedTransferUid,
  })

  const [lastIds, setLastIds] = useState<OwnershipTransferIds | null>(null)
  if (idsToShow && (lastIds?.transferUid !== idsToShow.transferUid || lastIds?.orgId !== idsToShow.orgId)) {
    setLastIds(idsToShow)
  }

  function close() {
    dismissedTransferUid = idsToShow?.transferUid ?? dismissedTransferUid
    urlParams.clear()
    rerender()
  }

  return { isOpen: idsToShow !== null, ids: lastIds, close }
}
