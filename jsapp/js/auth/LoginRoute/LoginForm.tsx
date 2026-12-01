import { Anchor, Stack, Text, Title } from '@mantine/core'
import { useForm } from '@mantine/form'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { FlowId } from '#/api/models/flowId'
import type { LoginBody } from '#/api/models/loginBody'
import type { SocialApp } from '#/api/models/socialApp'
import { useAllauthBrowserV1AuthLoginPost } from '#/api/react-query/authentication-allauth-headless'
import { withAuthFieldError } from '#/auth/AuthFieldError'
import SsoProviderButtonList from '#/auth/ProviderRoute/SsoProviderButtonList'
import { getGenericAllauthErrorMessage, getPendingFlowIds, splitAllauthErrors } from '#/auth/allauthErrors'
import { getRequiredFieldMessage, validateRequiredField } from '#/auth/authValidation'
import { useAuthRouteWithNext } from '#/auth/useNextRoute'
import ButtonNew from '#/components/common/ButtonNew'
import PasswordInput from '#/components/common/PasswordInput'
import TextInput from '#/components/common/TextInput'
import Alert from '#/components/common/alert'
import { AUTH_ROUTES } from '#/router/routerConstants'
import styles from './LoginForm.module.scss'

interface LoginFormValues {
  username: string
  password: string
}

/** How far the sign-in got, for the route to turn into a panel. */
export type LoginOutcome =
  /** Credentials accepted and the session exists. */
  | { kind: 'authenticated' }
  /** A session was already there, so there was nothing to sign in to. */
  | { kind: 'alreadyAuthenticated' }
  /** Right credentials, unconfirmed address. */
  | { kind: 'emailVerificationRequired' }
  /** Credentials accepted, and allauth wants a one-time code before it hands out the session. */
  | { kind: 'mfaRequired' }

export interface LoginFormProps {
  /** From `/api/v2/environment/`. The single sign-on providers this server advertises, if any. */
  socialApps: SocialApp[] | undefined
  /** Drops the signup link: with signup closed there is only a dead end behind it */
  isRegistrationClosed?: boolean
  onOutcome: (outcome: LoginOutcome) => void
}

/** The credentials, then the single sign-on providers. Password recovery etc. live elsewhere */
export default function LoginForm({ socialApps, isRegistrationClosed = false, onOutcome }: LoginFormProps) {
  const form = useForm<LoginFormValues>({
    // The uncontrolled mode is recommended by Mantine Corp
    mode: 'uncontrolled',
    initialValues: { username: '', password: '' },
    validate: {
      username: validateRequiredField,
      // Untrimmed, because spaces are a legitimate part of a password
      password: (value) => (value ? null : getRequiredFieldMessage()),
    },
  })

  // Errors that belong to no single input, shown in a banner above the form
  const [formErrors, setFormErrors] = useState<string[]>([])

  // So "Go back" on the reset screen still knows where the user was headed
  const resetPasswordRoute = useAuthRouteWithNext(AUTH_ROUTES.RESET_PASSWORD)

  const login = useAllauthBrowserV1AuthLoginPost({
    mutation: {
      // Rejections land here too, not in `onError`: allauth signals with status codes, so `fetchAllauth`
      // hands back every answer below 500 as data for us to read.
      onSuccess: (response) => {
        if (response.status === 200 && response.data.meta.is_authenticated) {
          onOutcome({ kind: 'authenticated' })
          return
        }
        // A 409 means a session was already in place
        if (response.status === 409) {
          onOutcome({ kind: 'alreadyAuthenticated' })
          return
        }
        // The credentials were right, and allauth is asking for one more thing before it hands out a session
        const pendingFlowIds = getPendingFlowIds(response)
        if (pendingFlowIds.includes(FlowId.verify_email)) {
          // `ACCOUNT_EMAIL_VERIFICATION = 'mandatory'`, the KPI default. Nothing was mailed - our
          // `AccountAdapter` declines allauth's resend on a headless login - so the panel has to offer one.
          onOutcome({ kind: 'emailVerificationRequired' })
          return
        }
        if (pendingFlowIds.includes(FlowId.mfa_authenticate)) {
          onOutcome({ kind: 'mfaRequired' })
          return
        }
        // Note: no screen for any other pending step. Login by code, phone verification and trusted devices are all
        // off in KPI, so after the password allauth only ever waits on one of the two above. Should a setting change,
        // this says so, rather than the generic error suggesting the password was wrong.
        if (pendingFlowIds.length > 0) {
          setFormErrors([t('Your account needs a login step that is not available here. Please contact support.')])
          return
        }
        const { fieldErrors, formErrors: bannerErrors } = splitAllauthErrors(response, ['username', 'password'])
        form.setErrors(fieldErrors)
        setFormErrors(bannerErrors)
      },
      // Only a 5xx or a dead connection gets this far. Handling it here rather than leaving it to the
      // global toast keeps the message next to the button that just failed.
      onError: () => setFormErrors([getGenericAllauthErrorMessage()]),
    },
  })

  const handleSubmit = (values: LoginFormValues) => {
    setFormErrors([])
    const body = { username: values.username.trim(), password: values.password } satisfies LoginBody
    login.mutate({ data: body })
  }

  return (
    <Stack gap='xl'>
      <Title order={1} size='h3' ta='center'>
        {t('Log in or create an account')}
      </Title>

      {/* `lg` matches the gaps around the SSO list's divider */}
      <Stack gap='lg'>
        {formErrors.length > 0 && (
          <Alert type='error' iconName='alert'>
            <Stack gap='xxs'>
              {formErrors.map((message) => (
                <Text key={message} inherit>
                  {message}
                </Text>
              ))}
            </Stack>
          </Alert>
        )}

        {/* Shows our field errors instead of the browser's popups */}
        <form onSubmit={form.onSubmit(handleSubmit)} noValidate>
          <Stack gap='xl'>
            <Stack gap='sm'>
              <TextInput
                label={t('Username')}
                autoComplete='username'
                key={form.key('username')}
                {...withAuthFieldError(form.getInputProps('username'))}
                required
              />

              {/* The recovery link belongs on the label's line, but outside the label */}
              <div className={styles.passwordField}>
                <PasswordInput
                  label={t('Password')}
                  autoComplete='current-password'
                  key={form.key('password')}
                  {...withAuthFieldError(form.getInputProps('password'))}
                  required
                />
                <Anchor
                  className={styles.forgotPasswordLink}
                  component={Link}
                  to={resetPasswordRoute}
                  size='sm'
                >
                  {t('Forgot password?')}
                </Anchor>
              </div>
            </Stack>

            <ButtonNew type='submit' size='lg' fullWidth loading={login.isPending}>
              {t('Log in')}
            </ButtonNew>
          </Stack>
        </form>

        <SsoProviderButtonList socialApps={socialApps} dividerPosition='top' />
      </Stack>

      {!isRegistrationClosed && (
        <Text ta='center'>
          {t('New user?')}&nbsp;
          <Anchor component={Link} to={AUTH_ROUTES.SIGNUP} inherit>
            {t('Create an account')}
          </Anchor>
        </Text>
      )}
    </Stack>
  )
}
