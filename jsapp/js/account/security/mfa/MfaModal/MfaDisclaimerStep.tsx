import { Group, Stack, Text } from '@mantine/core'
import ButtonNew from '#/components/common/ButtonNew'

interface MfaDisclaimerStepProps {
  /** Otherwise it's reconfiguring */
  isRegenerating: boolean
  onNext: () => void
}

/** What the change will invalidate, before the token is asked for */
export default function MfaDisclaimerStep({ isRegenerating, onNext }: MfaDisclaimerStepProps) {
  return (
    <Stack>
      <Text fw={600}>
        {isRegenerating
          ? t('Please note that generating new recovery codes will invalidate any previously generated codes.')
          : t(
              'Please note that in order to reconfigure two-factor authentication (2FA), the previous set up will first be deleted. Tokens or recovery codes from the previous set up will not be valid anymore.',
            )}
      </Text>

      {!isRegenerating && (
        <Text>
          {t(
            "Once your current 2FA has been deactivated, you'll be prompted to configure it again. If you cannot complete the process, 2FA will remain disabled for your account. " +
              'In this case, you can enable it again at any time through the usual process.',
          )}
        </Text>
      )}

      <Group justify='flex-end'>
        <ButtonNew onClick={onNext}>{t('Next')}</ButtonNew>
      </Group>
    </Stack>
  )
}
