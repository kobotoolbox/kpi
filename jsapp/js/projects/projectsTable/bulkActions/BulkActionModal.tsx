import { Group, Stack, Text } from '@mantine/core'
import { modals } from '@mantine/modals'
import type { AssetBulkRequest } from '#/api/models/assetBulkRequest'
import { useAssetsBulkCreate } from '#/api/react-query/manage-projects-and-library-content'
import ButtonNew from '#/components/common/ButtonNew'
import customViewStore from '#/projects/customViewStore'
import { invalidateSidebarQueries } from '#/sidebar/SidebarFormsList'
import { useProfile } from '#/stores/useProfile'
import { notify } from '#/utils'
import type { BulkActionModalProps } from './types'

export function BulkActionModal({
  assetUids,
  modalId,
  onRequestClose,
  action,
  confirmLabel,
  cancelLabel,
  message,
}: BulkActionModalProps) {
  const profile = useProfile()
  const orgUid = profile.currentLoggedAccount?.organization?.uid
  const bulkMutation = useAssetsBulkCreate()

  const onConfirm = () => {
    modals.updateModal({ modalId, withCloseButton: false, closeOnEscape: false, closeOnClickOutside: false })

    // The generated request type omits the `payload` wrapper the backend serializer requires
    const data = { payload: { asset_uids: assetUids, action } } as unknown as AssetBulkRequest

    bulkMutation.mutate(
      { data },
      {
        onSuccess: (response) => notify(response.data.detail),
        onSettled: () => {
          invalidateSidebarQueries(orgUid)
          customViewStore.fetchAssets()
          onRequestClose()
        },
      },
    )
  }

  return (
    <Stack gap='md'>
      <Text>{message}</Text>
      <Group justify='flex-end' mt='lg'>
        <ButtonNew variant='light' size='md' onClick={onRequestClose} disabled={bulkMutation.isPending}>
          {cancelLabel}
        </ButtonNew>
        <ButtonNew
          variant={action === 'unarchive' ? 'filled' : 'danger'}
          size='md'
          onClick={onConfirm}
          loading={bulkMutation.isPending}
        >
          {confirmLabel}
        </ButtonNew>
      </Group>
    </Stack>
  )
}
