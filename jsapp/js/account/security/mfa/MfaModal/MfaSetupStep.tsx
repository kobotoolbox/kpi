import { Anchor, Center, Group, Paper, Stack, Text } from '@mantine/core'
import { useForm } from '@mantine/form'
import { useEffect, useState } from 'react'
import { QRCode } from 'react-qr-code'
import type { CredentialField } from '#/account/security/reauthentication/reauthentication.api'
import MfaCodeInput from '#/auth/MfaCodeInput'
import { validatePassword, validateRequiredField } from '#/auth/authValidation'
import ButtonNew from '#/components/common/ButtonNew'
import PasswordInput from '#/components/common/PasswordInput'

export interface MfaSetupValues {
  /** A token from the authenticator app */
  code: string
  /** Empty when not needed */
  password: string
}

interface MfaSetupStepProps {
  /** The `otpauth://` URI behind both the QR code and the manual key */
  qrCodeUrl: string
  codeLength: number
  isPasswordNeeded: boolean
  /** Server refusals, shown by their field until it's edited */
  errors: Partial<Record<CredentialField, string>>
  isPending: boolean
  onSubmit: (values: MfaSetupValues) => void
}

/** Pulls the secret out of the URI, for typing it in by hand */
function getSecretKey(totpUrl: string): string | null {
  try {
    return new URL(totpUrl).searchParams.get('secret')
  } catch {
    return null
  }
}

export default function MfaSetupStep({
  qrCodeUrl,
  codeLength,
  isPasswordNeeded,
  errors,
  isPending,
  onSubmit,
}: MfaSetupStepProps) {
  const [isShowingKey, setIsShowingKey] = useState(false)

  const form = useForm<MfaSetupValues>({
    mode: 'uncontrolled',
    initialValues: { code: '', password: '' },
    validate: {
      code: validateRequiredField,
      password: (value) => (isPasswordNeeded ? validatePassword(value) : null),
    },
  })

  // `useForm` doesn't take errors as a prop, so they're copied in
  useEffect(() => {
    form.setErrors(errors)
  }, [errors])

  return (
    <form onSubmit={form.onSubmit(({ code, password }) => onSubmit({ code: code.trim(), password }))} noValidate>
      <Stack>
        <Text>
          {t(
            'Two-factor authentication (2FA) verifies your identity using an authenticator application in addition to your usual password. ' +
              'We recommend enabling two-factor authentication for an additional layer of protection.',
          )}
        </Text>

        {isShowingKey ? (
          <>
            <Text fw={600}>
              {t('Enter this key into your authenticator app to generate a ##number##-digit token').replace(
                '##number##',
                String(codeLength),
              )}
            </Text>

            <Paper p='md'>
              <Text ff='monospace' ta='center'>
                {getSecretKey(qrCodeUrl) ?? t('Could not generate secret key')}
              </Text>
            </Paper>

            <Center>
              <Anchor component='button' type='button' onClick={() => setIsShowingKey(false)}>
                {t('Take me back to QR code')}
              </Anchor>
            </Center>

            <Text>
              {t(
                'Once your authenticator app is set up, generate a ##number##-digit token and enter it in the field below.',
              ).replace('##number##', String(codeLength))}
            </Text>
          </>
        ) : (
          <>
            <Text fw={600}>
              {t('Scan QR code and enter the ##number##-digit token from the application').replace(
                '##number##',
                String(codeLength),
              )}
            </Text>

            <Center>
              {/* Flex drops the gap below the inline SVG */}
              <Paper p='md' display='flex'>
                <QRCode value={qrCodeUrl} size={170} />
              </Paper>
            </Center>

            <Text ta='center'>
              {t('No QR code?')}{' '}
              <Anchor component='button' type='button' onClick={() => setIsShowingKey(true)}>
                {t('Enter key manually')}
              </Anchor>
            </Text>

            <Text>
              {t(
                'After scanning the QR code image, the authenticator app will display a ##number##-digit code that you can enter below.',
              ).replace('##number##', String(codeLength))}
            </Text>
          </>
        )}

        <MfaCodeInput
          // There are no recovery codes yet, so no "or backup code" hint
          placeholder={undefined}
          // `data-autofocus` for when the modal opens, `autoFocus` for when the step shows later
          data-autofocus
          autoFocus
          key={form.key('code')}
          {...form.getInputProps('code')}
        />

        {isPasswordNeeded && (
          <PasswordInput
            label={t('Password')}
            description={t('Confirm your password to turn on two-factor authentication.')}
            autoComplete='current-password'
            key={form.key('password')}
            {...form.getInputProps('password')}
          />
        )}

        <Group justify='flex-end'>
          <ButtonNew type='submit' loading={isPending}>
            {t('Next')}
          </ButtonNew>
        </Group>
      </Stack>
    </form>
  )
}
