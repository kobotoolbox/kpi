import React from 'react'

import { useQueryClient } from '@tanstack/react-query'
import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import { archiveAsset, manageAssetSharing, unarchiveAsset } from '#/assetQuickActions'
import { getAssetDisplayName } from '#/assetUtils'
import { openDeleteAssetModal } from '#/components/DeleteAssetModal/openDeleteAssetModal'
import Button from '#/components/common/button'
import { userCan } from '#/components/permissions/utils'
import { ASSET_TYPES } from '#/constants'
import type { AssetResponse, ProjectViewAsset } from '#/dataInterface'
import styles from './projectActions.module.scss'

interface ProjectQuickActionsProps {
  asset: AssetResponse | ProjectViewAsset
}

/**
 * Quick Actions (Archive, Share, Delete) buttons. Use these when a single
 * project is selected in the Project Table.
 *
 * Note that for zero projects selected we display `ProjectQuickActionsEmpty`
 * instead.
 */
const ProjectQuickActions = ({ asset }: ProjectQuickActionsProps) => {
  const queryClient = useQueryClient()
  const [organization] = useOrganizationAssumed()
  // The `userCan` method requires `permissions` property to be present in the
  // `asset` object. For performance reasons `ProjectViewAsset` doesn't have
  // that property, and it is fine, as we don't expect Project View to have
  // a lot of options available.
  const isChangingPossible = userCan('change_asset', asset)
  const isManagingPossible = userCan('manage_asset', asset) || organization.request_user_role === MemberRoleEnum.admin
  const isProjectViewAsset = !('permissions' in asset)
  const isAdmin = organization.request_user_role === MemberRoleEnum.admin
  const isMmoMember = organization.is_mmo && organization.request_user_role === MemberRoleEnum.member

  // Button is enabled for anyone who may see either the confirm or blocker modal.
  // MMO members are checked for manage_asset (their deletion gate); non-MMO for delete_asset.
  const canOpenDeleteFlow = isAdmin || (isMmoMember ? userCan('manage_asset', asset) : userCan('delete_asset', asset))

  const resetProjectList = () => void queryClient.resetQueries({ queryKey: ['project-assets'] })

  function handleDelete() {
    openDeleteAssetModal(asset, getAssetDisplayName(asset).final, resetProjectList, resetProjectList)
  }

  return (
    <div className={styles.root}>
      {/* Archive / Unarchive */}
      {/* Archive a deployed project */}
      {asset.deployment_status === 'deployed' && (
        <Button
          isDisabled={!isChangingPossible || asset.asset_type !== ASSET_TYPES.survey.id || !asset.has_deployment}
          type='secondary'
          size='s'
          startIcon='archived'
          onClick={() => archiveAsset(asset, resetProjectList)}
          tooltip={t('Archive project')}
          tooltipPosition='right'
        />
      )}
      {/* Un-archive a deployed project */}
      {asset.deployment_status === 'archived' && (
        <Button
          isDisabled={!isChangingPossible || asset.asset_type !== ASSET_TYPES.survey.id || !asset.has_deployment}
          type='secondary'
          size='s'
          startIcon='archived'
          onClick={() => unarchiveAsset(asset, resetProjectList)}
          tooltip={t('Unarchive project')}
          tooltipPosition='right'
        />
      )}
      {/* Show tooltip, since drafts can't be archived/unarchived */}
      {asset.deployment_status === 'draft' && (
        <Button
          isDisabled
          type='secondary'
          size='s'
          startIcon='archived'
          tooltip={t('Draft project selected')}
          tooltipPosition='right'
        />
      )}

      {/* Share */}
      <Button
        isDisabled={!isManagingPossible && !isProjectViewAsset}
        type='secondary'
        size='s'
        startIcon='user-share'
        onClick={() => manageAssetSharing(asset)}
        tooltip={t('Share project')}
        tooltipPosition='right'
      />

      {/* Delete */}
      <Button
        isDisabled={!canOpenDeleteFlow}
        type='secondary-danger'
        size='s'
        startIcon='trash'
        onClick={handleDelete}
        tooltip={canOpenDeleteFlow ? t('Delete 1 project') : t('Delete project')}
        tooltipPosition='right'
      />
    </div>
  )
}

export default ProjectQuickActions
