import { Group, Stack, Text } from '@mantine/core'
import ButtonNew from '#/components/common/ButtonNew'
import ModalNew from '#/components/common/ModalNew'
import Alert from '#/components/common/alert'
import { type DeployError, DeployValidationError } from './deployError'

interface FormLandingRedeployPromptProps {
  onClose: () => void
  onConfirm: () => void
  isPending: boolean
  error: DeployError | null
}

export default function FormLandingRedeployPrompt({
  onClose,
  onConfirm,
  isPending,
  error,
}: FormLandingRedeployPromptProps) {
  return (
    <ModalNew opened onClose={onClose} title={t('Overwrite existing deployment')} size='sm' centered>
      <Stack>
        <Text>
          {t('This form has already been deployed. Are you sure you want overwrite the existing deployment?')}
        </Text>
        <Text fw={700}>{t('This action cannot be undone.')}</Text>
        {error && (
          <Alert iconName='alert' type='error'>
            {error.type === 'validation' ? <DeployValidationError error={error.error} /> : error.message}
          </Alert>
        )}
        <Group justify='flex-end'>
          <ButtonNew variant='light' onClick={onClose}>
            {t('Cancel')}
          </ButtonNew>
          <ButtonNew variant='danger' loading={isPending} onClick={onConfirm}>
            {t('Ok')}
          </ButtonNew>
        </Group>
      </Stack>
    </ModalNew>
  )
}
