import { Group, List, Paper, Stack, Text } from '@mantine/core'
import { useState } from 'react'
import ButtonNew from '#/components/common/ButtonNew'

interface MfaRecoveryCodesStepProps {
  codes: string[]
  onDownload: () => void
  /** Offered only after a download, as the codes never show again */
  onDone: () => void
}

export default function MfaRecoveryCodesStep({ codes, onDownload, onDone }: MfaRecoveryCodesStepProps) {
  const [isDownloaded, setIsDownloaded] = useState(false)

  function download() {
    onDownload()
    setIsDownloaded(true)
  }

  return (
    <Stack>
      <Text>
        {t(
          'The following recovery codes will help you access your account in case your authenticator app fails. These codes are unique and will not be stored in your Kobo account. ' +
            'This is your only opportunity to save them. Please download the file and keep it somewhere safe.',
        )}
      </Text>

      <Paper p='md'>
        <List listStyleType='none' ff='monospace' ta='center' spacing='xs'>
          {codes.map((code) => (
            <List.Item key={code}>{code}</List.Item>
          ))}
        </List>
      </Paper>

      <Group justify='flex-end'>
        <ButtonNew variant='light' onClick={download}>
          {t('Download codes')}
        </ButtonNew>
        <ButtonNew onClick={onDone} disabled={!isDownloaded}>
          {t('I saved my codes')}
        </ButtonNew>
      </Group>
    </Stack>
  )
}
