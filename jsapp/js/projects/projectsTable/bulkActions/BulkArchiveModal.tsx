import { Group, Stack, Text } from '@mantine/core'
import { modals } from '@mantine/modals'
import type { AssetBulkRequest } from '#/api/models/assetBulkRequest'
import { useAssetsBulkCreate } from '#/api/react-query/manage-projects-and-library-content'
import ButtonNew from '#/components/common/ButtonNew'
import customViewStore from '#/projects/customViewStore'
import { invalidateSidebarQueries } from '#/sidebar/SidebarFormsList'
import { useProfile } from '#/stores/useProfile'
import { notify } from '#/utils'

export interface BulkArchiveModalProps {
  assetUids: string[]
  modalId: string
  onRequestClose: () => void
}

export function BulkArchiveModal({ assetUids, modalId, onRequestClose }: BulkArchiveModalProps) {
  const profile = useProfile()
  const orgUid = profile.currentLoggedAccount?.organization?.uid
  const bulkMutation = useAssetsBulkCreate()

  const onConfirmArchive = async () => {
    modals.updateModal({ modalId, withCloseButton: false, closeOnEscape: false, closeOnClickOutside: false })

    try {
      // The generated request type omits the `payload` wrapper the backend serializer requires
      const data = { payload: { asset_uids: assetUids, action: 'archive' } } as unknown as AssetBulkRequest

      const response = await bulkMutation.mutateAsync({ data })

      notify(response.data.detail)
    } finally {
      invalidateSidebarQueries(orgUid)
      customViewStore.fetchAssets()
      onRequestClose()
    }
  }

  const count = String(assetUids.length)

  return (
    <Stack gap='md'>
      <Text>{t('Are you sure you want to archive ##count## projects?').replace('##count##', count)}</Text>
      <Group justify='flex-end' mt='lg'>
        <ButtonNew variant='light' size='md' onClick={onRequestClose} disabled={bulkMutation.isPending}>
          {t('Cancel')}
        </ButtonNew>
        <ButtonNew variant='danger' size='md' onClick={onConfirmArchive} loading={bulkMutation.isPending}>
          {t('Archive')}
        </ButtonNew>
      </Group>
    </Stack>
  )
}
