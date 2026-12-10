import { Code, Stack, Text } from '@mantine/core'
import React from 'react'
import { ServerError } from '#/api/ServerError'
import { replaceSupportEmail } from '#/textUtils'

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

/** Standalone so it can render in a modal now and inline in a prompt later. */
export function DeployValidationError({ error, asCode = false }: { error: string; asCode?: boolean }) {
  return (
    <Stack>
      <Text>{t('Your form cannot be deployed because it contains errors:')}</Text>
      {asCode ? <Code>{error}</Code> : <Text>{error}</Text>}
    </Stack>
  )
}
