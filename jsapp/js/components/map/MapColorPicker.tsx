import { Group, Radio, Stack, Text } from '@mantine/core'
import React from 'react'
import type { AssetMapStyles, ColorSetName } from '../../../js/dataInterface'

/** see `kobo.map.marker-colors.scss` for styling details of each set */
const COLOR_SETS: ColorSetName[] = ['a', 'b', 'c', 'd', 'e']

interface MapColorPickerProps {
  mapSettings: AssetMapStyles
  onChange: (colorSet: ColorSetName) => void
}

interface MapColorPickerState {
  selected: ColorSetName
}

export default class MapColorPicker extends React.Component<MapColorPickerProps, MapColorPickerState> {
  constructor(props: MapColorPickerProps) {
    super(props)

    this.state = {
      selected: props.mapSettings.colorSet ? props.mapSettings.colorSet : 'a',
    }
  }

  onChange(newSelectedSet: ColorSetName) {
    this.props.onChange(newSelectedSet)
    this.setState({ selected: newSelectedSet })
  }

  colorRows(set: ColorSetName, length = 10) {
    const colorRows = []
    for (let i = 1; i < length; i++) {
      colorRows.push(<span key={i} className={`map-marker map-marker-${set}${i}`} />)
    }
    return colorRows
  }

  render() {
    var radioButtons = COLOR_SETS.map((set) => {
      let length = 10
      let label: string | undefined
      if (set === 'a') {
        length = 16
      }
      if (set === 'a') {
        label = t('Best for qualitative data')
      }
      if (set === 'b') {
        label = t('Best for sequential data')
      }
      if (set === 'd') {
        label = t('Best for diverging data')
      }
      return (
        <Stack gap={0} key={set} align='center'>
          {label && <Text size='sm'>{label}</Text>}
          <Radio value={set} label={<Group gap={0}>{this.colorRows(set, length)}</Group>} />
        </Stack>
      )
    })

    return (
      <Radio.Group
        aria-label={t('Marker colors')}
        value={this.state.selected}
        onChange={(v) => this.onChange(v as ColorSetName)}
      >
        <Stack gap='xs'>{radioButtons}</Stack>
      </Radio.Group>
    )
  }
}
