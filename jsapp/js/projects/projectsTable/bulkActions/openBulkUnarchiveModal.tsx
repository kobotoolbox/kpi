import { modals } from '@mantine/modals'
import type { AssetResponse, ProjectViewAsset } from '#/dataInterface'
import { generateUuid } from '#/utils'
import { BulkActionModal } from './BulkActionModal'

/** Opens the bulk unarchive confirmation modal for the selected projects. */
export function openBulkUnarchiveModal(assets: Array<AssetResponse | ProjectViewAsset>) {
  const assetUids = assets.map((asset) => asset.uid)
  const isSingle = assets.length === 1
  const modalId = `bulk-unarchive-${generateUuid()}`

  const title = isSingle
    ? t('Unarchive 1 project')
    : t('Unarchive ##count## projects').replace('##count##', String(assetUids.length))

  const count = String(assetUids.length)

  modals.open({
    modalId,
    title,
    size: 'md',
    children: (
      <BulkActionModal
        assetUids={assetUids}
        onRequestClose={() => modals.close(modalId)}
        modalId={modalId}
        action='unarchive'
        confirmLabel={t('Unarchive')}
        cancelLabel={t('Cancel')}
        message={t('Are you sure you want to unarchive ##count## projects?').replace('##count##', count)}
      />
    ),
  })

  return {
    modalId,
    close: () => modals.close(modalId),
  }
}
