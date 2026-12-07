import { Stack, Text } from '@mantine/core'
import { useForm } from '@mantine/form'
import { useState } from 'react'
import { useAllauthBrowserV1AuthPasswordRequestPost } from '#/api/react-query/authentication-allauth-headless'
import AuthTitle from '#/auth/AuthContainer/AuthTitle'
import { withAuthFieldError } from '#/auth/AuthFieldError'
import GoBackButton from '#/auth/GoBackButton'
import { getGenericAllauthErrorMessage, splitAllauthErrors } from '#/auth/allauthErrors'
import { validateEmailFormat } from '#/auth/authValidation'
import ButtonNew from '#/components/common/ButtonNew'
import TextInput from '#/components/common/TextInput'
import Alert from '#/components/common/alert'

interface ResetPasswordFormValues {
  email: string
}

export interface ResetPasswordFormProps {
  onRequested: () => void
}

/** Asks for the address to mail a reset link to */
export default function ResetPasswordForm({ onRequested }: ResetPasswordFormProps) {
  const form = useForm<ResetPasswordFormValues>({
    // The uncontrolled mode is recommended by Mantine Corp
    mode: 'uncontrolled',
    initialValues: { email: '' },
    validate: { email: validateEmailFormat },
  })

  // Errors that belong to no single input, shown in a banner above the form
  const [formErrors, setFormErrors] = useState<string[]>([])

  const requestReset = useAllauthBrowserV1AuthPasswordRequestPost({
    mutation: {
      // Rejections land here too, not in `onError`: `fetchAllauth` hands back everything below 500 as data.
      onSuccess: (response) => {
        // 200 is the request being taken. Note: no 401 case, allauth only answers one with
        // `ACCOUNT_PASSWORD_RESET_BY_CODE_ENABLED`, which KPI leaves off.
        if (response.status === 200) {
          onRequested()
          return
        }
        const { fieldErrors, formErrors: bannerErrors } = splitAllauthErrors(response, ['email'])
        form.setErrors(fieldErrors)
        setFormErrors(bannerErrors)
      },
      // Only a 5xx or a dead connection gets here. Kept in the form so the message sits by the button.
      onError: () => setFormErrors([getGenericAllauthErrorMessage()]),
    },
  })

  const handleSubmit = (values: ResetPasswordFormValues) => {
    setFormErrors([])
    requestReset.mutate({ data: { email: values.email.trim() } })
  }

  return (
    <Stack gap='xl'>
      <Stack gap='md'>
        <AuthTitle>{t('Reset your password')}</AuthTitle>
        <Text>
          {t("Enter the email address associated with your account and we'll send you a link to reset your password")}
        </Text>
      </Stack>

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

      {/* `noValidate` because we want to validate the address ourselves */}
      <form onSubmit={form.onSubmit(handleSubmit)} noValidate>
        <Stack gap='xl'>
          <TextInput
            label={t('Email')}
            type='email'
            autoComplete='email'
            key={form.key('email')}
            {...withAuthFieldError(form.getInputProps('email'))}
            required
          />

          <Stack gap='xs'>
            <ButtonNew type='submit' size='lg' fullWidth loading={requestReset.isPending}>
              {t('Reset password')}
            </ButtonNew>
            <GoBackButton />
          </Stack>
        </Stack>
      </form>
    </Stack>
  )
}
