import type { ReactNode } from 'react'

import type { ModalProps } from '@mantine/core'
import { Box, Group, Stack } from '@mantine/core'
import ModalNew from '#/components/common/ModalNew'
import ProcessingActionButton from '#/components/common/ProcessingActionButton'

export interface ProcessingPromptModalProps extends Omit<ModalProps, 'title'> {
  /** Rendered as-is, so callers can combine an icon with the title text. */
  title: ReactNode
  /** Action button text, already translated. */
  label: string
  /** Main content of the dialog, e.g. a media preview relevant to the question type. */
  children: ReactNode
  /** Omit to hide the action button, e.g. when Processing isn't reachable for this response. */
  onAction?: () => void
  /** Shown at the start of the footer, e.g. `AttachmentActionButtons`. */
  footerActions?: ReactNode
}

/**
 * Generic dialog used to invite the user to send a submission response into
 * the Processing flow (e.g. to transcribe, translate, or otherwise analyze
 * it). The body content is provided by the caller since it depends on the
 * question type (audio, text, etc.), which lets this dialog be reused for
 * question types other than audio in the future.
 */
export default function ProcessingPromptModal(props: ProcessingPromptModalProps) {
  const { title, label, children, onAction, footerActions, ...modalProps } = props

  return (
    <ModalNew title={title} size='md' {...modalProps}>
      <Stack>
        {children}

        {(onAction || footerActions) && (
          <Group justify='flex-end'>
            {footerActions && <Box me='auto'>{footerActions}</Box>}
            {onAction && <ProcessingActionButton label={label} onClick={onAction} />}
          </Group>
        )}
      </Stack>
    </ModalNew>
  )
}
