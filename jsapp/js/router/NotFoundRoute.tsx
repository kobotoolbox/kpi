import { Image, Stack, Text } from '@mantine/core'
import DocumentTitle from 'react-document-title'
import { Link, useNavigate } from 'react-router-dom'
import AuthCard from '#/auth/AuthContainer/AuthCard'
import AuthPageFrame from '#/auth/AuthContainer/AuthPageFrame'
import AuthTitle from '#/auth/AuthContainer/AuthTitle'
import { useAuthStatus } from '#/auth/useAuthStatus'
import ButtonNew from '#/components/common/ButtonNew'
import { AUTH_ROUTES, PROJECTS_ROUTES } from '#/router/routerConstants'
import errorIllustration from '../../img/error-illustration.svg'

/** Whether Back stays in the app. react-router numbers its history entries in `idx`, from 0 on each page load. */
function hasPreviousAppPage() {
  const historyState: { idx?: number } | null = window.history.state
  // An address typed into the address bar gets no state, but the page before it is ours
  return historyState === null || (historyState.idx ?? 0) > 0
}

/** "Log in" without a session, "Go back" otherwise, a failed session check included. */
function NotFoundAction() {
  const { data: authStatus, isLoading } = useAuthStatus()
  const navigate = useNavigate()

  if (isLoading) {
    return (
      <ButtonNew size='lg' fullWidth loading>
        {t('Loading…')}
      </ButtonNew>
    )
  }

  if (authStatus?.isAuthenticated === false) {
    return (
      <ButtonNew component={Link} to={AUTH_ROUTES.LOGIN} size='lg' fullWidth>
        {t('Log in')}
      </ButtonNew>
    )
  }

  const goBack = () => {
    if (hasPreviousAppPage()) {
      navigate(-1)
    } else {
      // `replace`, so Back doesn't return to the missing page
      navigate(PROJECTS_ROUTES.MY_PROJECTS, { replace: true })
    }
  }

  return (
    <ButtonNew size='lg' fullWidth onClick={goBack}>
      {t('Go back')}
    </ButtonNew>
  )
}

/** Any route the app doesn't know. A standalone frame, like the server's own 404 page (`#/errorApp/ErrorPage`). */
export default function NotFoundRoute() {
  return (
    <DocumentTitle title={`${t('Page not found (404)')} | KoboToolbox`}>
      <AuthPageFrame>
        <AuthCard>
          <Stack gap='lg'>
            <Image src={errorIllustration} alt='' maw={252} mx='auto' mb='lg' />
            {/* Same copy as the server's 404 page, so both share one translation */}
            <AuthTitle>{t('Page not found (404)')}</AuthTitle>
            <Text ta='center'>
              {t('This page does not exist on the server. Please check the URL or link that sent you here.')}
            </Text>
            <NotFoundAction />
          </Stack>
        </AuthCard>
      </AuthPageFrame>
    </DocumentTitle>
  )
}
