import { Code } from '@mantine/core'
import { flattenErrorBody } from '#/api/flattenErrorBody'
import { replaceSupportEmail } from '#/textUtils'

interface DeployFailureMessageProps {
  /** The parsed error body of the failed deployment request, if there was one. */
  body: unknown
}

export default function DeployFailureMessage({ body }: DeployFailureMessageProps) {
  const json = typeof body === 'object' && body !== null ? (body as { detail?: string }) : null

  if (json?.detail) {
    return (
      <>
        <p>{t('your form cannot be deployed because it contains errors:')}</p>
        <Code block>{json.detail}</Code>
      </>
    )
  }

  return (
    <>
      <p>{replaceSupportEmail(t('if this problem persists, contact help@kobotoolbox.org'))}</p>
      <p>{flattenErrorBody(body) ?? t('please check your connection and try again.')}</p>
    </>
  )
}
