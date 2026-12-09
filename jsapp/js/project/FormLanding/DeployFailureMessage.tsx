import { Code } from '@mantine/core'
import { flattenErrorBody } from '#/api/flattenErrorBody'
import { replaceSupportEmail } from '#/textUtils'

interface DeployFailureMessageProps {
  /** The parsed error body of the failed deployment request, if there was one. */
  body: unknown
}

export default function DeployFailureMessage({ body }: DeployFailureMessageProps) {
  const json =
    typeof body === 'object' && body !== null ? (body as { xform_id_string?: string; detail?: string }) : null
  const supportMessage = <p>{replaceSupportEmail(t('if this problem persists, contact help@kobotoolbox.org'))}</p>

  if (json?.xform_id_string) {
    // TODO: now that the id_string is automatically generated, this failure
    // mode probably doesn't need special handling
    // see: https://github.com/kobotoolbox/kpi/issues/3902
    return (
      <>
        <p>{t('your form id was not valid:')}</p>
        <Code block>{json.xform_id_string}</Code>
        {supportMessage}
      </>
    )
  }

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
      {supportMessage}
      <p>{flattenErrorBody(body) ?? t('please check your connection and try again.')}</p>
    </>
  )
}
