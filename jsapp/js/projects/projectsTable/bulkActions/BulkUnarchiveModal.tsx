import { Group, Stack, Text } from '@mantine/core'
import { modals } from '@mantine/modals'
import { useState } from 'react'
import { fetchPost, handleApiFail } from '#/api'
import { endpoints } from '#/api.endpoints'
import ButtonNew from '#/components/common/ButtonNew'
import type { FailResponse } from '#/dataInterface'
import customViewStore from '#/projects/customViewStore'
import { invalidateSidebarQueries } from '#/sidebar/SidebarFormsList'
import { useProfile } from '#/stores/useProfile'
import { notify } from '#/utils'
import type { AssetsBulkAction, AssetsBulkResponse, BulkModalProps } from './types'

export function BulkUnarchiveModal({ assetUids, modalId, onRequestClose }: BulkModalProps) {
  const profile = useProfile()
  const orgUid = profile.currentLoggedAccount?.organization?.uid
  const [isConfirmUnarchivePending, setisConfirmUnarchivePending] = useState(false)

  const onConfirmUnarchive = async () => {
    setisConfirmUnarchivePending(true)
    modals.updateModal({ modalId, withCloseButton: false, closeOnEscape: false, closeOnClickOutside: false })

    const payload: { asset_uids: string[]; action: AssetsBulkAction } = {
      asset_uids: assetUids,
      action: 'unarchive',
    }

    try {
      const response = await fetchPost<AssetsBulkResponse>(
        endpoints.ASSETS_BULK_URL,
        { payload },
        { notifyAboutError: false },
      )

      notify(response.detail)
    } catch (err) {
      handleApiFail(err as FailResponse)
    } finally {
      invalidateSidebarQueries(orgUid)
      customViewStore.fetchAssets()
      setisConfirmUnarchivePending(false)
      onRequestClose()
    }
  }

  const count = String(assetUids.length)

  return (
    <Stack gap='md'>
      <Text>{t('Are you sure you want to unarchive ##count## projects?').replace('##count##', count)}</Text>
      <Group justify='flex-end' mt='lg'>
        <ButtonNew variant='light' size='md' onClick={onRequestClose} disabled={isConfirmUnarchivePending}>
          {t('Cancel')}
        </ButtonNew>
        <ButtonNew variant='danger' size='md' onClick={onConfirmUnarchive} loading={isConfirmUnarchivePending}>
          {t('Unarchive')}
        </ButtonNew>
      </Group>
    </Stack>
  )
}
