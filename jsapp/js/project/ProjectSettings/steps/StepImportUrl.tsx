import { Stack } from '@mantine/core'
import React from 'react'
import Button from '#/components/common/ButtonNew'
import TextInput from '#/components/common/TextInput'
import Alert from '#/components/common/alert'
import { getSupportUrl } from '#/supportUrls'
import styles from '../ProjectSettings.module.scss'
import BackButton from '../components/BackButton'
import type { StepName } from '../constants'

interface StepImportUrlProps {
  importUrl: string
  onImportUrlChange: (value: string) => void
  importUrlButton: string
  importUrlButtonEnabled: boolean
  onImportFromURL: (evt: React.FormEvent<HTMLFormElement> | React.MouseEvent<HTMLButtonElement>) => void
  previousStep: StepName | null
  onBack: () => void
  isBackDisabled: boolean
  modalStyle: string | null
  importError: React.ReactNode
}

export default function StepImportUrl({
  importUrl,
  onImportUrlChange,
  importUrlButton,
  importUrlButtonEnabled,
  onImportFromURL,
  previousStep,
  onBack,
  isBackDisabled,
  modalStyle,
  importError,
}: StepImportUrlProps) {
  return (
    <form className={modalStyle || undefined}>
      <div className={styles.uploadInstructions}>
        {t('Enter a valid XLSForm URL in the field below.')}
        <br />

        {getSupportUrl('importXlsformViaUrl') && (
          <a href={getSupportUrl('importXlsformViaUrl')} target='_blank'>
            {t('Having issues? See this help article.')}
          </a>
        )}
      </div>

      <Stack gap='md'>
        {importError && (
          <Alert iconName='alert' type='error'>
            {importError}
          </Alert>
        )}

        <div className={styles.input}>
          <TextInput
            type='url'
            label={t('URL')}
            placeholder='https://'
            value={importUrl}
            onChange={(evt) => onImportUrlChange(evt.currentTarget.value)}
          />
        </div>
      </Stack>

      <footer className={styles.modalFooter}>
        <BackButton previousStep={previousStep} isDisabled={isBackDisabled} onClick={onBack} />

        <Button type='submit' size='lg' onClick={onImportFromURL} disabled={!importUrlButtonEnabled}>
          {importUrlButton}
        </Button>
      </footer>
    </form>
  )
}
