import type { AssetResponse, ProjectViewAsset } from '#/dataInterface'

export interface BulkArchiveState {
  action: 'archive' | 'unarchive' | null
  tooltip: string
}

export const getBulkArchiveState = (assets: Array<AssetResponse | ProjectViewAsset>): BulkArchiveState => {
  const isAllArchived = assets.every((asset) => asset.deployment_status === 'archived')
  const isAllDeployedStatus = assets.every((asset) => asset.deployment_status === 'deployed')
  const includesDraftStatus = assets.filter((asset) => asset.deployment_status === 'draft')

  if (isAllDeployedStatus) {
    return { action: 'archive', tooltip: t('Archive') }
  } else if (isAllArchived) {
    return { action: 'unarchive', tooltip: t('Unarchive') }
  } else if (includesDraftStatus.length > 0) {
    return {
      action: null,
      tooltip: includesDraftStatus.length === 1 ? t('Draft project selected') : t('Draft projects selected'),
    }
  } else {
    return { action: null, tooltip: t('Multiple statuses selected') }
  }
}
