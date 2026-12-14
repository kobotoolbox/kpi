import React from 'react'

import { Group, Radio, Text } from '@mantine/core'
import { recordEntries } from '#/utils'
import styles from './reportTypeEditor.module.scss'
import { CHART_STYLES } from './reportsConstants'
import type { ReportStyle, ReportStyleName } from './reportsConstants'

interface ReportTypeEditorProps {
  onChange: (newType: ReportStyleName) => void
  /** The style that is being edited */
  style: ReportStyle
}

export default function ReportTypeEditor(props: ReportTypeEditorProps) {
  return (
    <Radio.Group value={props.style.report_type} onChange={(value) => props.onChange(value as ReportStyleName)}>
      <Group justify='center' pt='6px'>
        {recordEntries(CHART_STYLES).map(([, styleDefinition]) => (
          <Radio.Card
            key={styleDefinition.value}
            value={styleDefinition.value}
            className={styles.style}
            data-name={styleDefinition.value}
            p='md'
          >
            <Text className={styles.styleLabel} ta='center'>
              {styleDefinition.label}
            </Text>
          </Radio.Card>
        ))}
      </Group>
    </Radio.Group>
  )
}
