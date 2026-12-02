import { type ReactNode, useState } from 'react'

import { Tooltip } from '@mantine/core'
import subscriptionStore from '#/account/subscriptionStore'
import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import {
  useOrganizationsOwnershipTransfersCancelPartialUpdate,
  useOrganizationsOwnershipTransfersCreate,
  useOrganizationsOwnershipTransfersResendCreate,
} from '#/api/react-query/user-team-organization-usage'
import Menu from '#/components/common/Menu'
import envStore from '#/envStore'
import { FeatureFlag, useFeatureFlag } from '#/featureFlags'
import router from '#/router/router'
import { ROUTES } from '#/router/routerConstants'
import { useProfile } from '#/stores/useProfile'
import { KOBO_Z_INDEX } from '#/theme/kobo/zIndex'
import { notify } from '#/utils'
import MemberRemoveModal from './MemberRemoveModal'
import TransferTeamOwnershipModal from './TransferTeamOwnershipModal'
import { getSimpleMMOLabel } from './organization.utils'

interface MemberActionsDropdownProps {
  target: ReactNode
  targetUsername: string
  targetFullName?: string | null
  targetRole?: MemberRoleEnum | null
  /** The target member's active ownership transfer, if any */
  targetOwnershipTransfer?: OrganizationOwnershipTransfer | null
  /** Some member of the team has an active ownership transfer */
  teamHasActiveOwnershipTransfer?: boolean
  orgName: string
  orgId: string
  /**
   * The role of the currently logged in user, i.e. the role of the user that
   * wants to do the actions (not the role of the target member).
   */
  currentUserRole: MemberRoleEnum
}

/** A menu item that can't be used right now, with the reason as its tooltip. */
function DisabledMenuItem({ label, reason }: { label: string; reason: string }) {
  return (
    <Tooltip label={reason} zIndex={KOBO_Z_INDEX.dropdownTooltip}>
      <Menu.Item data-disabled aria-disabled closeMenuOnClick={false}>
        {label}
      </Menu.Item>
    </Tooltip>
  )
}

/**
 * A dropdown with all actions that can be taken towards an organization member.
 */
export default function MemberActionsDropdown({
  target,
  targetUsername,
  targetFullName,
  targetRole,
  orgName,
  orgId,
  currentUserRole,
  targetOwnershipTransfer,
  teamHasActiveOwnershipTransfer,
}: MemberActionsDropdownProps) {
  const profile = useProfile()
  const isTransferOwnershipEnabled = useFeatureFlag(FeatureFlag.transferTeamOwnershipEnabled)
  const [isRemoveModalVisible, setIsRemoveModalVisible] = useState(false)
  const [isTransferOwnerVisible, setIsTransferOwnerVisible] = useState(false)
  const transferMutation = useOrganizationsOwnershipTransfersCreate()
  const resendMutation = useOrganizationsOwnershipTransfersResendCreate({
    mutation: { onSuccess: () => notify(t('Ownership transfer request resent')) },
  })
  const cancelMutation = useOrganizationsOwnershipTransfersCancelPartialUpdate({
    mutation: { onSuccess: () => notify(t('Ownership transfer request cancelled')) },
  })
  const isRespondingToTransfer = resendMutation.isPending || cancelMutation.isPending

  // Accepted or in progress transfers can't be resent or cancelled anymore, but still block everything else
  const isTransferPending = targetOwnershipTransfer?.status === OrganizationOwnershipTransferStatusEnum.pending

  // Wait for session
  if (!profile.currentLoggedAccount?.username) {
    return null
  }

  // Should Not Happen™, but let's make it foolproof :) Members are not allowed
  // to do anything here under any circumstances.
  if (currentUserRole === MemberRoleEnum.member) {
    return null
  }

  // If logged in user is an admin and tries to remove themselves, we need
  // different UI - thus we check it here.
  const isAdminRemovingSelf = Boolean(
    targetUsername === profile.currentLoggedAccount?.username && currentUserRole === MemberRoleEnum.admin,
  )

  // Different button label when user is removing themselves
  let removeButtonLabel = t('Remove')
  if (isAdminRemovingSelf) {
    const mmoLabel = getSimpleMMOLabel(envStore.data, subscriptionStore.activeSubscriptions[0], false, false)
    removeButtonLabel = t('Leave ##TEAM_OR_ORGANIZATION##').replace('##TEAM_OR_ORGANIZATION##', mmoLabel)
  }

  const onRemovalConfirmation = () => {
    setIsRemoveModalVisible(false)
    if (isAdminRemovingSelf) {
      // Redirect to account root after leaving the organization
      router.navigate(ROUTES.ACCOUNT_ROOT)
    }
  }

  function renderOwnerTransferItems() {
    const transferInProgressReason = t('Team transfer in progress')

    if (targetOwnershipTransfer && isTransferPending) {
      const ids = { uidOrganization: orgId, uid: targetOwnershipTransfer.uid }
      return (
        <>
          <Menu.Item variant='light' disabled={isRespondingToTransfer} onClick={() => resendMutation.mutate(ids)}>
            {t('Resend request')}
          </Menu.Item>
          <Menu.Item variant='danger' disabled={isRespondingToTransfer} onClick={() => cancelMutation.mutate(ids)}>
            {t('Cancel request')}
          </Menu.Item>
        </>
      )
    }

    if (targetOwnershipTransfer) {
      return <DisabledMenuItem label={t('Cancel request')} reason={transferInProgressReason} />
    }

    // Only starting a transfer is behind the flag, so an existing one can always be handled
    if (!isTransferOwnershipEnabled || targetRole !== MemberRoleEnum.admin) {
      return null
    }

    if (teamHasActiveOwnershipTransfer) {
      return <DisabledMenuItem label={t('Make owner')} reason={transferInProgressReason} />
    }

    return (
      <Menu.Item variant='light' onClick={() => setIsTransferOwnerVisible(true)}>
        {t('Make owner')}
      </Menu.Item>
    )
  }

  const ownerTransferItems = currentUserRole === MemberRoleEnum.owner ? renderOwnerTransferItems() : null

  return (
    <>
      {isRemoveModalVisible && (
        <MemberRemoveModal
          username={targetUsername}
          isRemovingSelf={isAdminRemovingSelf}
          onConfirmDone={onRemovalConfirmation}
          onCancel={() => setIsRemoveModalVisible(false)}
        />
      )}

      <TransferTeamOwnershipModal
        username={targetUsername}
        targetFullName={targetFullName}
        orgName={orgName}
        isModalOpen={isTransferOwnerVisible}
        isSendingTransferRequest={transferMutation.isPending}
        onCancel={() => setIsTransferOwnerVisible(false)}
        onConfirm={(showBillingDetails) =>
          transferMutation.mutate(
            {
              uidOrganization: orgId,
              data: { recipient: targetUsername, billing_review_requested: showBillingDetails },
            },
            { onSuccess: () => setIsTransferOwnerVisible(false) },
          )
        }
      />

      <Menu offset={0} position='bottom-end'>
        <Menu.Target>{target}</Menu.Target>

        <Menu.Dropdown>
          {ownerTransferItems && (
            <>
              {ownerTransferItems}
              <Menu.Divider />
            </>
          )}
          <Menu.Item
            variant='danger'
            onClick={() => setIsRemoveModalVisible(true)}
            disabled={!!targetOwnershipTransfer}
          >
            {removeButtonLabel}
          </Menu.Item>
        </Menu.Dropdown>
      </Menu>
    </>
  )
}
