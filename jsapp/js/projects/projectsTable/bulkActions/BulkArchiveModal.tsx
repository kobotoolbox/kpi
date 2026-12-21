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
import type { AssetsBulkAction, AssetsBulkResponse } from './types'

export interface BulkArchiveModalProps {
  assetUids: string[]
  modalId: string
  onRequestClose: () => void
}

export function BulkArchiveModal({ assetUids, modalId, onRequestClose }: BulkArchiveModalProps) {
  const profile = useProfile()
  const orgUid = profile.currentLoggedAccount?.organization?.uid
  const [isConfirmArchivePending, setIsConfirmArchivePending] = useState(false)

  const onConfirmArchive = async () => {
    setIsConfirmArchivePending(true)
    modals.updateModal({ modalId, withCloseButton: false, closeOnEscape: false, closeOnClickOutside: false })

    const payload: { asset_uids: string[]; action: AssetsBulkAction } = {
      asset_uids: assetUids,
      action: 'archive',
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
      setIsConfirmArchivePending(false)
      onRequestClose()
    }
  }

  const count = String(assetUids.length)

  return (
    <Stack gap='md'>
      <Text>{t('Are you sure you want to archive ##count## projects?').replace('##count##', count)}</Text>
      <Group justify='flex-end' mt='lg'>
        <ButtonNew variant='light' size='md' onClick={onRequestClose} disabled={isConfirmArchivePending}>
          {t('Cancel')}
        </ButtonNew>
        <ButtonNew variant='danger' size='md' onClick={onConfirmArchive} loading={isConfirmArchivePending}>
          {t('Archive')}
        </ButtonNew>
      </Group>
    </Stack>
  )
}
