import React from 'react'

import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import Button from '#/components/common/button'
import { userCan } from '#/components/permissions/utils'
import { ASSET_TYPES } from '#/constants'
import type { AssetResponse, ProjectViewAsset } from '#/dataInterface'
import { openBulkArchiveModal } from './bulkActions/openBulkArchiveModal'
import { openBulkDeleteModal } from './bulkActions/openBulkDeleteModal'
import { openBulkUnarchiveModal } from './bulkActions/openBulkUnarchiveModal'
import actionsStyles from './projectActions.module.scss'

interface ProjectBulkActionsProps {
  /** A list of selected assets for bulk operations. */
  assets: Array<AssetResponse | ProjectViewAsset>
}

/**
 * "Bulk" Quick Actions buttons. Use these when two or more projects are
 * selected in the Project Table.
 */
export default function ProjectBulkActions({ assets }: ProjectBulkActionsProps) {
  const [organization] = useOrganizationAssumed()

  const isChangingPossible = assets.every((asset) => userCan('change_asset', asset))
  const isManagingPossible =
    assets.every((asset) => userCan('manage_asset', asset)) || organization.request_user_role === MemberRoleEnum.admin
  const isAdmin = organization.request_user_role === MemberRoleEnum.admin
  const isMmoMember = organization.is_mmo && organization.request_user_role === MemberRoleEnum.member

  const isAllSurveys = assets.every((asset) => asset.asset_type === ASSET_TYPES.survey.id)
  const isAllDeployed = assets.every((asset) => asset.has_deployment)
  const isAllArchived = assets.every((asset) => asset.deployment_status === 'archived')
  const isAllDeployedStatus = assets.every((asset) => asset.deployment_status === 'deployed')
  const isMixedStatus = !isAllArchived && !isAllDeployedStatus
  const includesDraftStatus = assets.filter((asset) => asset.deployment_status === 'draft')

  // Button is enabled for anyone who may see either the confirm or blocker modal.
  // Non-MMO: all selected assets must be deletable
  const canOpenDeleteModal =
    isAdmin ||
    (isMmoMember
      ? assets.every((asset) => userCan('manage_asset', asset))
      : assets.every((asset) => userCan('delete_asset', asset)))

  const tooltipForDelete = canOpenDeleteModal
    ? t('Delete ##count## projects').replace('##count##', String(assets.length))
    : t('Delete projects')

  return (
    <div className={actionsStyles.root}>
      {/* Archive */}
      {isAllDeployedStatus && (
        <Button
          isDisabled={!isChangingPossible || !isAllSurveys || !isAllDeployed || !isManagingPossible}
          type='secondary'
          size='s'
          startIcon='archived'
          tooltip={t('Archive')}
          tooltipPosition='right'
          onClick={() => openBulkArchiveModal(assets)}
        />
      )}
      {/* Unarchive */}
      {isAllArchived && (
        <Button
          isDisabled={!isChangingPossible || !isAllSurveys || !isAllDeployed || !isManagingPossible}
          type='secondary'
          size='s'
          startIcon='archived'
          tooltip={t('Unarchive')}
          tooltipPosition='right'
          onClick={() => openBulkUnarchiveModal(assets)}
        />
      )}
      {/* Show tooltip, since drafts can't be archived/unarchived */}
      {includesDraftStatus.length > 0 && (
        <Button
          isDisabled
          type='secondary'
          size='s'
          startIcon='archived'
          tooltip={includesDraftStatus.length === 1 ? t('Draft project selected') : t('Draft projects selected')}
          tooltipPosition='right'
        />
      )}
      {/* Show tooltip, since only one status state should be selected */}
      {isMixedStatus && includesDraftStatus.length === 0 && (
        <Button
          isDisabled
          type='secondary'
          size='s'
          startIcon='archived'
          tooltip={t('Multiple statuses selected')}
          tooltipPosition='right'
        />
      )}
      {/* Share - Bulk action not supported yet */}
      <Button
        isDisabled
        type='secondary'
        size='s'
        startIcon='user-share'
        tooltip={t('Coming soon')}
        tooltipPosition='right'
      />
      {/* Delete */}
      <Button
        isDisabled={!canOpenDeleteModal}
        type='secondary-danger'
        size='s'
        startIcon='trash'
        onClick={() => openBulkDeleteModal(assets)}
        tooltip={tooltipForDelete}
        tooltipPosition='right'
      />
    </div>
  )
}
