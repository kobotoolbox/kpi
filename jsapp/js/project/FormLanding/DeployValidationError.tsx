import { ScrollArea, Stack, Text } from '@mantine/core'
import { ServerError } from '#/api/ServerError'
import Alert from '#/components/common/alert'
import { replaceSupportEmail } from '#/textUtils'
import styles from './deployValidationError.module.scss'

export type DeployError =
  // Form validation errors are actionable by the user.
  | { type: 'validation'; error: string }
  // Anything else (network failure, server error) gets a generic message with a support contact.
  | { type: 'generic'; message: string }

export function getDeployError(err: unknown): DeployError {
  const status = err instanceof ServerError ? err.response.status : undefined
  const body = err instanceof ServerError ? (err.parsedResponse as { error?: unknown } | null) : null

  if (status === 400 && typeof body?.error === 'string') {
    return { type: 'validation', error: body.error }
  }

  const message =
    status === undefined
      ? t(
          'Could not deploy this form. Please check your connection and try again. If the problem persists, contact help@kobotoolbox.org',
        )
      : t(
          'Could not deploy this form (error ##status##). Please try again. If the problem persists, contact help@kobotoolbox.org',
        ).replace('##status##', String(status))

  return { type: 'generic', message: replaceSupportEmail(message) }
}

export function DeployValidationError({ error }: { error: string }) {
  return (
    <Alert iconName='alert' type='error'>
      <Stack>
        <Text>{t('Your form cannot be deployed because it contains errors:')}</Text>
        <ScrollArea.Autosize mah={300} type='auto' offsetScrollbars>
          <Text className={styles.validationError}>{error}</Text>
        </ScrollArea.Autosize>
      </Stack>
    </Alert>
  )
}
