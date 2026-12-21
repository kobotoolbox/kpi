import { Anchor, Group, Stack, Text } from '@mantine/core'
import { useForm } from '@mantine/form'
import { useEffect } from 'react'
import type { CredentialField } from '#/account/security/reauthentication/reauthentication.api'
import MfaCodeInput from '#/auth/MfaCodeInput'
import { validateRequiredField } from '#/auth/authValidation'
import ButtonNew from '#/components/common/ButtonNew'

interface MfaTokenStepProps {
  codeLength: number
  /** Otherwise it's deactivating, which reconfiguring starts with too */
  isRegenerating: boolean
  /** Server refusals, shown by their field until it's edited */
  errors: Partial<Record<CredentialField, string>>
  isPending: boolean
  onSubmit: (code: string) => void
  onShowHelp: () => void
}

/** Asks for a token or a recovery code before 2FA is changed */
export default function MfaTokenStep({
  codeLength,
  isRegenerating,
  errors,
  isPending,
  onSubmit,
  onShowHelp,
}: MfaTokenStepProps) {
  const form = useForm({
    mode: 'uncontrolled',
    initialValues: { code: '' },
    validate: { code: validateRequiredField },
  })

  // `useForm` doesn't take errors as a prop, so they're copied in
  useEffect(() => {
    form.setErrors(errors)
  }, [errors])

  const instruction = isRegenerating
    ? t(
        'Please enter your ##number##-digit authenticator token or one of your recovery codes to regenerate your backup codes.',
      )
    : t(
        'Please enter your ##number##-digit authenticator token or one of your recovery codes to deactivate two-factor authentication.',
      )

  return (
    <form onSubmit={form.onSubmit(({ code }) => onSubmit(code.trim()))} noValidate>
      <Stack>
        <Text fw={600}>{instruction.replace('##number##', String(codeLength))}</Text>

        {/* `data-autofocus` for when the modal opens, `autoFocus` for when the step shows later */}
        <MfaCodeInput data-autofocus autoFocus key={form.key('code')} {...form.getInputProps('code')} />

        <Group justify='space-between'>
          <Anchor component='button' type='button' onClick={onShowHelp}>
            {t('Problems with your token?')}
          </Anchor>

          <ButtonNew type='submit' loading={isPending}>
            {t('Next')}
          </ButtonNew>
        </Group>
      </Stack>
    </form>
  )
}
