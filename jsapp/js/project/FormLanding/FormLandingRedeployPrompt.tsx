import { Group, Stack, Text } from '@mantine/core'
import ButtonNew from '#/components/common/ButtonNew'
import ModalNew from '#/components/common/ModalNew'
import Alert from '#/components/common/alert'
import { type DeployError, DeployValidationError } from './DeployValidationError'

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
  const isValidationError = error?.type === 'validation'

  return (
    <ModalNew opened onClose={onClose} title={t('Overwrite existing deployment')} centered>
      <Stack>
        {!error && (
          <>
            <Text>
              {t('This form has already been deployed. Are you sure you want overwrite the existing deployment?')}
            </Text>
            <Text fw={700}>{t('This action cannot be undone.')}</Text>
          </>
        )}
        {error?.type === 'validation' && <DeployValidationError error={error.error} />}
        {error?.type === 'generic' && (
          <Alert iconName='alert' type='error'>
            {error.message}
          </Alert>
        )}
        <Group justify='flex-end'>
          <ButtonNew variant='light' onClick={onClose}>
            {isValidationError ? t('Close') : t('Cancel')}
          </ButtonNew>
          {!isValidationError && (
            <ButtonNew variant='danger' loading={isPending} onClick={onConfirm}>
              {error ? t('Retry') : t('Ok')}
            </ButtonNew>
          )}
        </Group>
      </Stack>
    </ModalNew>
  )
}
