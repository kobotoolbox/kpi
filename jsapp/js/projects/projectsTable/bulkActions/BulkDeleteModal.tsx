import { useState } from 'react'

import { Group, Stack, Text } from '@mantine/core'
import { modals } from '@mantine/modals'
import { useQueryClient } from '@tanstack/react-query'
import { type OrvalFetchError, onErrorDefaultHandler } from '#/api/onErrorDefaultHandler'
import { useAssetsBulkCreate } from '#/api/react-query/manage-projects-and-library-content'
import ButtonNew from '#/components/common/ButtonNew'
import Checkbox from '#/components/common/checkbox'
import { invalidateSidebarQueries } from '#/sidebar/SidebarFormsList'
import { useProfile } from '#/stores/useProfile'
import { notify } from '#/utils'

export interface BulkDeleteModalProps {
  assetUids: string[]
  modalId: string
  onRequestClose: () => void
}

export function BulkDeleteModal({ assetUids, modalId, onRequestClose }: BulkDeleteModalProps) {
  const queryClient = useQueryClient()
  const profile = useProfile()
  const orgUid = profile.currentLoggedAccount?.organization?.uid

  const [isDataChecked, setIsDataChecked] = useState(false)
  const [isFormChecked, setIsFormChecked] = useState(false)
  const [isRecoverChecked, setIsRecoverChecked] = useState(false)

  const bulkDelete = useAssetsBulkCreate<OrvalFetchError>({
    mutation: {
      onSuccess: (response) => {
        invalidateSidebarQueries(orgUid)
        void queryClient.resetQueries({ queryKey: ['project-assets'] })
        notify(response.data.detail)
      },
      onError: (error, variables, context) => {
        invalidateSidebarQueries(orgUid)
        void queryClient.resetQueries({ queryKey: ['project-assets'] })
        onErrorDefaultHandler(error, variables, context)
      },
      onSettled: () => onRequestClose(),
    },
  })

  function onConfirmDelete() {
    modals.updateModal({ modalId, withCloseButton: false, closeOnEscape: false, closeOnClickOutside: false })
    // TODO: The generated `AssetBulkRequest` type has a type mismatch: it expects `action` and
    // `asset_uids` at the request root, and types `asset_uids` as a nested object. The API expects
    // `{ payload: { action, asset_uids: string[] } }`. We need to update the schema
    bulkDelete.mutate({ data: { payload: { asset_uids: assetUids, action: 'delete' } } as any })
  }

  const count = String(assetUids.length)

  return (
    <Stack gap='md'>
      <Text>{t('You are about to permanently delete ##count## projects').replace('##count##', count)}</Text>

      <Checkbox
        checked={isDataChecked}
        onChange={setIsDataChecked}
        label={t('All data gathered for these projects will be deleted')}
      />

      <Checkbox
        checked={isFormChecked}
        onChange={setIsFormChecked}
        label={t('Forms associated with these projects will be deleted')}
      />

      <strong>
        <Checkbox
          checked={isRecoverChecked}
          onChange={setIsRecoverChecked}
          label={t('I understand that if I delete these projects I will not be able to recover them')}
        />
      </strong>

      <Group justify='flex-end' mt='lg'>
        <ButtonNew variant='light' size='md' onClick={onRequestClose} disabled={bulkDelete.isPending}>
          {t('Cancel')}
        </ButtonNew>
        <ButtonNew
          variant='danger'
          size='md'
          onClick={onConfirmDelete}
          disabled={!isDataChecked || !isFormChecked || !isRecoverChecked}
          loading={bulkDelete.isPending}
        >
          {t('Delete')}
        </ButtonNew>
      </Group>
    </Stack>
  )
}
