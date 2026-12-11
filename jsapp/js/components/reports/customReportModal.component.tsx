import { useState } from 'react'
import ModalNew from '#/components/common/ModalNew'
import type { CustomReportSettings, ReportsResponse } from '#/components/reports/reportsConstants'
import type { AssetResponse } from '#/dataInterface'
import CustomReportEditor from './customReportEditor.component'

interface CustomReportModalProps {
  opened: boolean
  onClose: () => void
  customReport?: CustomReportSettings
  reportData: ReportsResponse[]
  asset: AssetResponse
}

/** Modal for creating or editing a custom report. */
export default function CustomReportModal(props: CustomReportModalProps) {
  const [isDeleteConfirmOpen, setIsDeleteConfirmOpen] = useState(false)

  return (
    <ModalNew
      opened={props.opened}
      onClose={props.onClose}
      title={t('Custom Report')}
      size='lg'
      // Every open modal listens for Escape, so only the confirmation on top should react to it
      closeOnEscape={!isDeleteConfirmOpen}
    >
      {props.customReport && (
        <CustomReportEditor
          // Content stays mounted while fading out, so a quick reopen needs a fresh editor
          key={props.customReport.crid}
          reportData={props.reportData}
          customReport={props.customReport}
          asset={props.asset}
          onClose={props.onClose}
          onDeleteConfirmChange={setIsDeleteConfirmOpen}
        />
      )}
    </ModalNew>
  )
}
