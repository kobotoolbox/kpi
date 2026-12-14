import { Box, Group, Radio } from '@mantine/core'
import React from 'react'
import styles from './reportColorsEditor.module.scss'
import { CHART_COLOR_SETS } from './reportsConstants'
import type { ChartColorSet, ReportStyle } from './reportsConstants'

interface ReportColorsEditorProps {
  onChange: (newColors: string[]) => void
  /** The style that is being edited */
  style: ReportStyle
}

export default function ReportColorsEditor(props: ReportColorsEditorProps) {
  function onStyleChange(value: number) {
    let newColors = CHART_COLOR_SETS[0].colors
    if (CHART_COLOR_SETS[value]?.colors) {
      newColors = CHART_COLOR_SETS[value].colors
    }
    props.onChange(newColors)
  }

  /**
   * Checks if given set of colors is the one that is being used by the style
   * that is being edited in this component instance.
   */
  function isChecked(set: ChartColorSet) {
    return JSON.stringify(props.style.report_colors) === JSON.stringify(set.colors)
  }

  const checkedIndex = CHART_COLOR_SETS.findIndex(isChecked)

  return (
    <Radio.Group
      className={styles.root}
      value={checkedIndex === -1 ? null : checkedIndex.toString()}
      onChange={(value) => onStyleChange(Number.parseInt(value))}
    >
      <Group>
        {CHART_COLOR_SETS.map((set, index) => (
          <Radio.Card
            key={JSON.stringify(set.colors)}
            className={styles.card}
            name='chart_colors'
            value={index.toString()}
          >
            <Group justify='center' gap={0} wrap='nowrap' className={styles.colors}>
              {CHART_COLOR_SETS[index].colors.map((color) => (
                <Box key={color} bg={color} />
              ))}
            </Group>
          </Radio.Card>
        ))}
      </Group>
    </Radio.Group>
  )
}
