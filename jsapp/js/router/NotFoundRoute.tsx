import { Image, Stack, Text } from '@mantine/core'
import DocumentTitle from 'react-document-title'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import AuthCard from '#/auth/AuthContainer/AuthCard'
import AuthPageFrame from '#/auth/AuthContainer/AuthPageFrame'
import AuthTitle from '#/auth/AuthContainer/AuthTitle'
import { useAuthStatus } from '#/auth/useAuthStatus'
import ButtonNew from '#/components/common/ButtonNew'
import { AUTH_ROUTES, PROJECTS_ROUTES } from '#/router/routerConstants'
import errorIllustration from '../../img/error-illustration.svg'

/** "Log in" without a session, "Go back" otherwise, a failed session check included. */
function NotFoundAction() {
  const { data: authStatus, isLoading } = useAuthStatus()
  const navigate = useNavigate()
  // react-router keys the first page of a visit `default`, so there's no page of ours to go back to
  const isFirstPage = useLocation().key === 'default'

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
    if (isFirstPage) {
      // `replace`, so Back doesn't return to the missing page
      navigate(PROJECTS_ROUTES.MY_PROJECTS, { replace: true })
    } else {
      navigate(-1)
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
