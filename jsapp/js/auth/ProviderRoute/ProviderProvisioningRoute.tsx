import { Loader, Stack, Text, Title } from '@mantine/core'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import DocumentTitle from 'react-document-title'
import { Link } from 'react-router-dom'
import { socialAccountsProvisioningCreate } from '#/api/react-query/authentication'
import AuthCard from '#/auth/AuthContainer/AuthCard'
import CheckInboxPanel from '#/auth/RegisterRoute/CheckInboxPanel'
import { goToPage } from '#/auth/nextUrl'
import ButtonNew from '#/components/common/ButtonNew'
import { ROOT_URL } from '#/constants'
import { AUTH_ROUTES } from '#/router/routerConstants'

const POLL_INTERVAL_MS = 3_000
/** Past the server's `SCIM_PROVISIONING_TIMEOUT` (60 s, `kobo_scim/constants.py`), so its `expired` arrives first. */
const CLIENT_TIMEOUT_MS = 65_000

function WaitingPanel() {
  return (
    <Stack gap='md' ta='center'>
      <Title order={1} size='h3'>
        {t('Provisioning your account…')}
      </Title>
      <Loader mx='auto' />
      <Text>{t('Please wait while your account is being set up. This will only take a moment.')}</Text>
    </Stack>
  )
}

function TimedOutPanel() {
  return (
    <Stack gap='md' ta='center'>
      <Title order={1} size='h3'>
        {t('Provisioning your account…')}
      </Title>
      <Text>{t('Sorry, provisioning data were not received for your account. Please try again later.')}</Text>
      <ButtonNew component={Link} to={AUTH_ROUTES.LOGIN} size='lg' fullWidth>
        {t('Back to login')}
      </ButtonNew>
    </Stack>
  )
}

export interface ProviderProvisioningRouteProps {
  /** What to do once the session exists, handed the URL to leave for */
  onAuthenticated?: (url: string) => void
}

/**
 * Where a first single sign-on login waits while the identity provider creates the account over SCIM. The server
 * holds the login and finishes it on the poll that finds the account.
 */
export default function ProviderProvisioningRoute({ onAuthenticated = goToPage }: ProviderProvisioningRouteProps) {
  const [isPastDeadline, setIsPastDeadline] = useState(false)

  const provisioning = useQuery({
    queryKey: ['socialAccountsProvisioning'],
    // A POST, so orval only generates a mutation hook for it.
    queryFn: () => socialAccountsProvisioningCreate(),
    select: (response) => response.data,
    // Off once answered: the server drops the pending login then, so any later poll (on focus, say) says `expired`
    enabled: (query) => {
      const answer = query.state.data?.data
      return !isPastDeadline && !answer?.ready && !answer?.expired
    },
    retry: false,
    // A failed poll is simply retried on the next one, and the deadline covers a server that never answers.
    throwOnError: () => false,
    refetchInterval: POLL_INTERVAL_MS,
    // Otherwise a login waiting in a background tab can run out of time on the server
    refetchIntervalInBackground: true,
  })
  const status = provisioning.data
  const verificationEmail = status?.ready ? status.verification_email : null
  const destinationUrl = status?.ready && !verificationEmail ? (status.redirect_url ?? `${ROOT_URL}/`) : null

  useEffect(() => {
    const deadline = setTimeout(() => setIsPastDeadline(true), CLIENT_TIMEOUT_MS)
    return () => clearTimeout(deadline)
  }, [])

  // Leaving for the app is a side effect, so it cannot happen while rendering
  useEffect(() => {
    if (destinationUrl) {
      onAuthenticated(destinationUrl)
    }
  }, [destinationUrl, onAuthenticated])

  function renderPanel() {
    if (verificationEmail) {
      return <CheckInboxPanel email={verificationEmail} />
    }
    // Ready past the deadline only means the app is still loading
    if (status?.expired || (isPastDeadline && !status?.ready)) {
      return <TimedOutPanel />
    }
    return <WaitingPanel />
  }

  return (
    <DocumentTitle title={`${t('Provisioning your account…')} | KoboToolbox`}>
      <AuthCard>{renderPanel()}</AuthCard>
    </DocumentTitle>
  )
}
