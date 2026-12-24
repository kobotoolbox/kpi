import { Image, Stack, Text, Title } from '@mantine/core'
import { useState } from 'react'
import DocumentTitle from 'react-document-title'
import { Link, useParams } from 'react-router-dom'
import {
  getAllauthBrowserV1AuthPasswordResetGetQueryKey,
  useAllauthBrowserV1AuthPasswordResetGet,
} from '#/api/react-query/authentication-allauth-headless'
import AuthAside, { shouldRenderAuthAside } from '#/auth/AuthContainer/AuthAside'
import AuthCard from '#/auth/AuthContainer/AuthCard'
import AuthTitle from '#/auth/AuthContainer/AuthTitle'
import { useAuthEnvironment } from '#/auth/AuthContainer/useAuthEnvironment'
import { useAuthRouteWithNext } from '#/auth/useNextRoute'
import ButtonNew from '#/components/common/ButtonNew'
import emailEnvelopeIllustration from '../../../img/email-envelope-illustration.svg'
import NewPasswordForm, { type NewPasswordOutcome } from './NewPasswordForm'

/** The new password is in place */
function PasswordChangedPanel() {
  const loginRoute = useAuthRouteWithNext()

  return (
    <Stack gap='md' ta='center'>
      <Image src={emailEnvelopeIllustration} alt='' maw={190} mx='auto' />

      <Title order={1} size='h3'>
        {t('Password has been successfully changed')}
      </Title>

      <ButtonNew component={Link} to={loginRoute} size='lg' fullWidth>
        {t('Go back to Login')}
      </ButtonNew>
    </Stack>
  )
}

/** Missing, expired or already used key */
function ResetFailedPanel() {
  const loginRoute = useAuthRouteWithNext()

  return (
    <Stack gap='md' ta='center'>
      <Title order={1} size='h3'>
        {t('Password reset failed')}
      </Title>

      <Text>{t('This password reset link is no longer valid. You can request a new one from the login screen.')}</Text>

      <ButtonNew component={Link} to={loginRoute} size='lg' fullWidth>
        {t('Go back to Login')}
      </ButtonNew>
    </Stack>
  )
}

interface LinkCheckErrorPanelProps {
  onRetry: () => void
  isRetrying: boolean
}

/** A 5xx or dead connection says nothing about the key, so this offers a retry rather than calling it dead */
function LinkCheckErrorPanel({ onRetry, isRetrying }: LinkCheckErrorPanelProps) {
  return (
    <Stack gap='md' ta='center'>
      <Title order={1} size='h3'>
        {t('Something went wrong')}
      </Title>
      <Text>{t('We could not check your password reset link. Please check your connection and try again.')}</Text>
      <ButtonNew size='lg' fullWidth loading={isRetrying} onClick={onRetry}>
        {t('Retry')}
      </ButtonNew>
    </Stack>
  )
}

/** Waiting on the key lookup, which is the first thing this screen does. */
function CheckingLinkPanel() {
  return (
    <Stack gap='md'>
      <AuthTitle>{t('Create new password')}</AuthTitle>
      <Text>{t('Checking your password reset link…')}</Text>
    </Stack>
  )
}

/** Second half of password recovery: where the link in the reset email lands, to pick the new password */
export default function NewPasswordRoute() {
  const { key = '' } = useParams<{ key: string }>()
  // Remounting on the key keeps a second link from inheriting the first one's panel
  return <NewPasswordPanels key={key} resetKey={key} />
}

function NewPasswordPanels({ resetKey }: { resetKey: string }) {
  const { data } = useAuthEnvironment()
  const [outcome, setOutcome] = useState<NewPasswordOutcome | null>(null)

  const keyCheck = useAllauthBrowserV1AuthPasswordResetGet({
    // allauth takes the reset key in this header, not in the URL
    request: { headers: { 'X-Password-Reset-Key': resetKey } },
    query: {
      // The generated query key ignores the header, so without the key two links would share an entry
      queryKey: [...getAllauthBrowserV1AuthPasswordResetGetQueryKey(), resetKey],
      enabled: Boolean(resetKey),
      retry: false,
      // A rejected key arrives as data, not an error, so the verdict is reached here. Note: no 409 case, allauth only
      // sends one with `ACCOUNT_PASSWORD_RESET_BY_CODE_ENABLED`, which KPI leaves off.
      select: (response) => (response.status === 200 ? 'valid' : 'invalid'),
    },
  })

  function renderCard() {
    if (outcome?.kind === 'changed') {
      return (
        <AuthCard>
          <PasswordChangedPanel />
        </AuthCard>
      )
    }
    // A key that was refused up front, one that expired while the form sat open, or no key in the URL at all
    if (!resetKey || keyCheck.data === 'invalid' || outcome?.kind === 'keyRejected') {
      return (
        <AuthCard>
          <ResetFailedPanel />
        </AuthCard>
      )
    }
    // The lookup failing is not the key failing, so this is a retry rather than the failure screen.
    if (keyCheck.isError && !keyCheck.data) {
      return (
        <AuthCard>
          <LinkCheckErrorPanel onRetry={() => keyCheck.refetch()} isRetrying={keyCheck.isFetching} />
        </AuthCard>
      )
    }
    // The supporting column goes on the states that still have the form ahead of them, so it does not
    // appear from nowhere once the key checks out. The endings above get the plain card.
    const aside = shouldRenderAuthAside(data?.authConfiguration) && (
      <AuthAside
        imageUrl={data?.authConfiguration.supporting_image_url}
        text={data?.authConfiguration.supporting_text}
      />
    )
    if (!keyCheck.data) {
      return (
        <AuthCard aside={aside}>
          <CheckingLinkPanel />
        </AuthCard>
      )
    }
    return (
      <AuthCard aside={aside}>
        <NewPasswordForm resetKey={resetKey} onOutcome={setOutcome} />
      </AuthCard>
    )
  }

  return <DocumentTitle title={`${t('Create new password')} | KoboToolbox`}>{renderCard()}</DocumentTitle>
}
