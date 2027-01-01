import { Stack } from '@mantine/core'
import ButtonNew from '#/components/common/ButtonNew'
import Alert from '#/components/common/alert'

interface Props {
  message: string
  onTryAgain: () => void
}

export default function ProcessingError({ message, onTryAgain }: Props) {
  return (
    <Stack align='center' p='xl' gap='lg'>
      <Alert mt='md' type='error' iconName='alert' w='100%'>
        {message}
      </Alert>
      <ButtonNew size='md' onClick={onTryAgain}>
        {t('Try again')}
      </ButtonNew>
    </Stack>
  )
}
