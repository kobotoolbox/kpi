import { useReducer, useState } from 'react'
import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import {
  getOrganizationsOwnershipTransfersListQueryKey,
  useOrganizationsOwnershipTransfersList,
} from '#/api/react-query/user-team-organization-usage'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import { useAuthStatus } from '#/auth/useAuthStatus'
import { type OwnershipTransferIds, getOwnershipTransferToShow } from './ownershipTransferToShow'
import { useOwnershipTransferParams } from './useOwnershipTransferParams'

const PENDING_PARAMS = { status: 'pending' }

/**
 * Whether the user closed the modal during this page load.
 */
let isDismissed = false

/**
 * Which ownership transfer to show the accept modal for: the one linked from the request email, or else a pending one
 * sent to the user, until they close it for this page load.
 *
 * Once open, it stays open until closed, even if the transfer stops being pending meanwhile: accepting it does that,
 * and the modal may still have a step to show. The ids stick around after closing, so the modal keeps its content
 * while it fades out.
 */
export function useOwnershipTransferToShow() {
  const urlParams = useOwnershipTransferParams()
  const [organization] = useOrganizationAssumed()
  const { data: authStatus } = useAuthStatus()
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
    username: authStatus?.user?.username,
    isDismissed,
  })

  const [lastIds, setLastIds] = useState<OwnershipTransferIds | null>(null)
  if (idsToShow && (lastIds?.transferUid !== idsToShow.transferUid || lastIds?.orgId !== idsToShow.orgId)) {
    setLastIds(idsToShow)
  }

  function close() {
    isDismissed = true
    // Only when the link opened it
    if (urlParams.ids) {
      urlParams.clear()
    }
    rerender()
  }

  return { isOpen: idsToShow !== null || (lastIds !== null && !isDismissed), ids: lastIds, close }
}
