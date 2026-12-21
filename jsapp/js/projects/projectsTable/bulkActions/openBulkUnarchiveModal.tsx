import { modals } from '@mantine/modals'
import type { AssetResponse, ProjectViewAsset } from '#/dataInterface'
import { generateUuid } from '#/utils'
import { BulkUnarchiveModal } from './BulkUnarchiveModal'

/** Opens the bulk unarchive confirmation modal for the selected projects. */
export function openBulkUnarchiveModal(assets: Array<AssetResponse | ProjectViewAsset>) {
  const assetUids = assets.map((asset) => asset.uid)
  const isSingle = assets.length === 1
  const modalId = `bulk-unarchive-${generateUuid()}`

  const title = isSingle
    ? t('Unarchive 1 project')
    : t('Unarchive ##count## projects').replace('##count##', String(assetUids.length))

  modals.open({
    modalId,
    title,
    size: 'md',
    children: (
      <BulkUnarchiveModal assetUids={assetUids} onRequestClose={() => modals.close(modalId)} modalId={modalId} />
    ),
  })

  return {
    modalId,
    close: () => modals.close(modalId),
  }
}
