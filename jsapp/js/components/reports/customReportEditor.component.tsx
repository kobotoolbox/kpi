import { Group, Stack, Text } from '@mantine/core'
import { useDisclosure } from '@mantine/hooks'
import { omit } from 'lodash-es'
import { useEffect, useState } from 'react'
import { actions } from '#/actions'
import { handleApiFail } from '#/api'
import ButtonNew from '#/components/common/ButtonNew'
import ModalNew from '#/components/common/ModalNew'
import TextInput from '#/components/common/TextInput'
import MultiCheckbox, { type MultiCheckboxItem } from '#/components/common/multiCheckbox'
import type { CustomReportSettings, ReportsResponse } from '#/components/reports/reportsConstants'
import type { AssetResponse, FailResponse } from '#/dataInterface'
import styles from './customReportEditor.module.scss'
import { getReportRowTranslatedLabel } from './reports.utils'

interface CustomReportEditorProps {
  reportData: ReportsResponse[]
  customReport: CustomReportSettings
  asset: AssetResponse
  onClose: () => void
  /** Lets the parent modal ignore Escape while the delete confirmation is open. */
  onDeleteConfirmChange?: (isOpen: boolean) => void
}

/**
 * This component is being used to create or modify custom report.
 */
export default function CustomReportEditor(props: CustomReportEditorProps) {
  const [customReport, setCustomReport] = useState<CustomReportSettings>(props.customReport)
  const [isPending, setIsPending] = useState(false)
  const [isDeleteConfirmOpen, deleteConfirm] = useDisclosure(false, {
    onOpen: () => props.onDeleteConfirmChange?.(true),
    onClose: () => props.onDeleteConfirmChange?.(false),
  })

  useEffect(() => {
    const unlisteners = [
      actions.reports.setCustom.completed.listen(() => setIsPending(false)),
      actions.reports.setCustom.failed.listen((response: FailResponse) => {
        handleApiFail(response)
        setIsPending(false)
      }),
    ]
    return () => unlisteners.forEach((clb) => clb())
  }, [])

  const questionItems: MultiCheckboxItem[] = props.reportData.map((item) => ({
    name: item.name,
    label: getReportRowTranslatedLabel(item, props.asset.content?.survey, 0),
    checked: customReport.questions.includes(item.name),
  }))

  function onQuestionsChange(items: MultiCheckboxItem[]) {
    const listedNames = items.map((item) => item.name)
    // `reportData` skips questions without data, so we keep those as they were
    const unlistedQuestions = customReport.questions.filter((name) => !listedNames.includes(name))
    const checkedQuestions = items.filter((item) => item.checked).map((item) => item.name)
    setCustomReport({ ...customReport, questions: [...unlistedQuestions, ...checkedQuestions] })
  }

  /** Pass `null` to delete report */
  function updateAssetCustomReports(newReport: CustomReportSettings | null) {
    const { crid } = customReport
    const assetCustomReports =
      newReport === null ? omit(props.asset.report_custom, crid) : { ...props.asset.report_custom, [crid]: newReport }
    actions.reports.setCustom(props.asset.uid, assetCustomReports, crid)
    setIsPending(true)
  }

  return (
    <Stack>
      <TextInput
        // Modal focuses this on open
        data-autofocus
        label={t('Report name')}
        value={customReport.name}
        placeholder={t('Untitled Report')}
        onChange={(evt) => setCustomReport({ ...customReport, name: evt.currentTarget.value })}
      />

      <MultiCheckbox
        type='bare'
        className={styles.questions}
        label={<Text fw='bold'>{t('Include the following questions:')}</Text>}
        hasBulkSelect
        items={questionItems}
        onChange={onQuestionsChange}
      />

      <Group>
        {props.asset.report_custom?.[customReport.crid] && (
          <ButtonNew variant='danger' onClick={deleteConfirm.open} loading={isPending}>
            {t('Delete')}
          </ButtonNew>
        )}

        <Group ml='auto'>
          <ButtonNew variant='light' onClick={props.onClose} disabled={isPending}>
            {t('Cancel')}
          </ButtonNew>

          <ButtonNew onClick={() => updateAssetCustomReports(customReport)} loading={isPending}>
            {t('Save')}
          </ButtonNew>
        </Group>
      </Group>

      {/* Declarative, so it opens above this modal (`openKoboConfirmModal` would open below it) */}
      <ModalNew opened={isDeleteConfirmOpen} onClose={deleteConfirm.close} title={t('Delete report?')}>
        <Stack>
          <Text>{t('Are you sure you want to delete this report?')}</Text>

          <Group justify='flex-end'>
            <ButtonNew variant='light' onClick={deleteConfirm.close}>
              {t('Cancel')}
            </ButtonNew>

            <ButtonNew
              variant='danger'
              onClick={() => {
                deleteConfirm.close()
                updateAssetCustomReports(null)
              }}
            >
              {t('Delete')}
            </ButtonNew>
          </Group>
        </Stack>
      </ModalNew>
    </Stack>
  )
}
