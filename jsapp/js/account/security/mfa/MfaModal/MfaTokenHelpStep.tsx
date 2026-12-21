import { Group, Stack, Text } from '@mantine/core'
import InjectedHtml from '#/auth/AuthContainer/InjectedHtml'
import ButtonNew from '#/components/common/ButtonNew'

interface MfaTokenHelpStepProps {
  /** HTML from `/environment`, set by the admin */
  helpText: string
  onBack: () => void
  onClose: () => void
}

export default function MfaTokenHelpStep({ helpText, onBack, onClose }: MfaTokenHelpStepProps) {
  return (
    <Stack>
      <Text fw={600}>{t('Issues with the token')}</Text>

      <InjectedHtml html={helpText} />

      <Group justify='flex-end'>
        <ButtonNew variant='light' onClick={onBack}>
          {t('Back')}
        </ButtonNew>
        <ButtonNew onClick={onClose}>{t('OK')}</ButtonNew>
      </Group>
    </Stack>
  )
}
