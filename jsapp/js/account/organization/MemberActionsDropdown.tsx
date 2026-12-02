import { type ReactNode, useState } from 'react'

import { Menu } from '@mantine/core'
import subscriptionStore from '#/account/subscriptionStore'
import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import { useOrganizationsOwnershipTransfersCreate } from '#/api/react-query/user-team-organization-usage'
import envStore from '#/envStore'
import { FeatureFlag, useFeatureFlag } from '#/featureFlags'
import router from '#/router/router'
import { ROUTES } from '#/router/routerConstants'
import { useProfile } from '#/stores/useProfile'
import MemberRemoveModal from './MemberRemoveModal'
import TransferTeamOwnershipModal from './TransferTeamOwnershipModal'
import { getSimpleMMOLabel } from './organization.utils'

interface MemberActionsDropdownProps {
  target: ReactNode
  targetUsername: string
  targetFullName?: string | null
  targetRole?: MemberRoleEnum | null
  isPendingOwnershipTransfer?: boolean
  orgName: string
  orgId: string
  /**
   * The role of the currently logged in user, i.e. the role of the user that
   * wants to do the actions (not the role of the target member).
   */
  currentUserRole: MemberRoleEnum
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
  isPendingOwnershipTransfer,
}: MemberActionsDropdownProps) {
  const profile = useProfile()
  const isTransferOwnershipEnabled = useFeatureFlag(FeatureFlag.transferTeamOwnershipEnabled)
  const [isRemoveModalVisible, setIsRemoveModalVisible] = useState(false)
  const [isTransferOwnerVisible, setIsTransferOwnerVisible] = useState(false)
  const transferMutation = useOrganizationsOwnershipTransfersCreate()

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
          {currentUserRole === MemberRoleEnum.owner &&
            (isPendingOwnershipTransfer ? (
              <>
                <Menu.Item variant='light'>{t('Resend invitation')}</Menu.Item>
                <Menu.Item variant='danger'>{t('Cancel invitation')}</Menu.Item>
              </>
            ) : (
              isTransferOwnershipEnabled &&
              targetRole === MemberRoleEnum.admin && (
                <>
                  <Menu.Item variant='light' onClick={() => setIsTransferOwnerVisible(true)}>
                    {t('Make owner')}
                  </Menu.Item>
                  <Menu.Divider />
                </>
              )
            ))}
          <Menu.Item
            variant='danger'
            onClick={() => setIsRemoveModalVisible(true)}
            disabled={isPendingOwnershipTransfer}
          >
            {removeButtonLabel}
          </Menu.Item>
        </Menu.Dropdown>
      </Menu>
    </>
  )
}
