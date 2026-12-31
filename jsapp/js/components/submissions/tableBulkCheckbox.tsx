import './tableBulkCheckbox.scss'
import React from 'react'
import { type LimitedCount, formatCount } from '#/api/limitedCount'
import CheckboxNew from '#/components/common/CheckboxNew'
import Menu from '#/components/common/Menu'
import Icon from '#/components/common/icon'

interface TableBulkCheckboxProps {
  visibleRowsCount: number
  selectedRowsCount: number
  totalRowsCount: LimitedCount
  onSelectAllPages: () => void
  onSelectCurrentPage: () => void
  onClearSelection: () => void
}

export default function TableBulkCheckbox(props: TableBulkCheckboxProps) {
  function onSelectAllPages() {
    props.onSelectAllPages()
  }

  function onSelectCurrentPage() {
    props.onSelectCurrentPage()
  }

  function onToggleCurrentPage() {
    if (props.selectedRowsCount === props.visibleRowsCount) {
      onClearSelection()
    } else {
      onSelectCurrentPage()
    }
  }

  function onClearSelection() {
    props.onClearSelection()
  }

  return (
    <div className='table-bulk-checkbox'>
      <CheckboxNew checked={props.selectedRowsCount === props.visibleRowsCount} onChange={onToggleCurrentPage} />

      <Menu>
        <Menu.Target>
          <button type='button' className='table-bulk-checkbox-trigger'>
            <Icon name='caret-down' size='s' />
          </button>
        </Menu.Target>
        <Menu.Dropdown>
          <Menu.Item onClick={onSelectAllPages}>
            {t('Select all results (##count##)').replace('##count##', formatCount(props.totalRowsCount))}
          </Menu.Item>

          <Menu.Item onClick={onSelectCurrentPage}>
            {t('Select visible results (##count##)').replace('##count##', String(props.visibleRowsCount))}
          </Menu.Item>

          <Menu.Item onClick={onClearSelection}>{t('None')}</Menu.Item>
        </Menu.Dropdown>
      </Menu>
    </div>
  )
}
