import { useEffect, useState } from 'react'

import { Group, Stack } from '@mantine/core'
import { modals } from '@mantine/modals'
import { actions } from '#/actions'
import ButtonNew from '#/components/common/ButtonNew'
import CheckboxNew from '#/components/common/CheckboxNew'
import type { BulkSubmissionsRequest } from '#/dataInterface'
import { generateUuid } from '#/utils'

interface BulkDeleteSubmissionsModalProps {
  assetUid: string
  request: BulkSubmissionsRequest
  message: string
  modalId: string
}

function BulkDeleteSubmissionsModal({ assetUid, request, message, modalId }: BulkDeleteSubmissionsModalProps) {
  const [isConfirmed, setIsConfirmed] = useState(false)
  const [isPending, setIsPending] = useState(false)

  useEffect(() => {
    const close = () => modals.close(modalId)
    const unlistenCompleted = actions.submissions.bulkDelete.completed.listen(close)
    const unlistenFailed = actions.submissions.bulkDelete.failed.listen(close)
    return () => {
      unlistenCompleted()
      unlistenFailed()
    }
  }, [modalId])

  function onConfirmDelete() {
    setIsPending(true)
    modals.updateModal({ modalId, withCloseButton: false, closeOnEscape: false, closeOnClickOutside: false })
    actions.submissions.bulkDelete(assetUid, request)
  }

  return (
    <Stack gap='md'>
      <CheckboxNew
        checked={isConfirmed}
        onChange={(evt) => setIsConfirmed(evt.currentTarget.checked)}
        label={message}
      />

      <Group justify='flex-end' mt='lg'>
        <ButtonNew variant='light' size='md' onClick={() => modals.close(modalId)} disabled={isPending}>
          {t('Cancel')}
        </ButtonNew>
        <ButtonNew variant='danger' size='md' onClick={onConfirmDelete} disabled={!isConfirmed} loading={isPending}>
          {t('Delete selected')}
        </ButtonNew>
      </Group>
    </Stack>
  )
}

export function openBulkDeleteSubmissionsModal(props: Omit<BulkDeleteSubmissionsModalProps, 'modalId'>) {
  const modalId = `bulk-delete-submissions-${generateUuid()}`
  modals.open({
    modalId,
    title: t('Delete selected submissions'),
    size: 'md',
    children: <BulkDeleteSubmissionsModal {...props} modalId={modalId} />,
  })
}
