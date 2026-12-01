import { Box, Checkbox, Stack } from '@mantine/core'
import cx from 'classnames'
import { useId } from 'react'
import styles from './multiCheckbox.module.scss'

export type MultiCheckboxType = 'bare' | 'frame'

export interface MultiCheckboxItem {
  /** any other properties will be passed back with onChange */
  [propName: string]: any
  checked: boolean
  disabled?: boolean
  label: string
  hint?: string
}

interface MultiCheckboxProps {
  /** Influences how the component looks. */
  type: MultiCheckboxType
  items: MultiCheckboxItem[]
  /** Use this to disable all checkboxes - useful for blocking changes while loading. */
  disabled?: boolean
  /** Returns whole list whenever any item changes */
  onChange: (items: MultiCheckboxItem[]) => void
  /** Additional class names. */
  className?: string
}

/**
 * A MultiCheckbox generic component.
 */
export default function MultiCheckbox(props: MultiCheckboxProps) {
  const hintIdPrefix = useId()

  function onChange(itemIndex: number, isChecked: boolean) {
    const updatedList = props.items.map((item, currentItemIndex) => {
      if (currentItemIndex !== itemIndex) {
        return item
      }

      return {
        ...item,
        checked: isChecked,
      }
    })

    props.onChange(updatedList)
  }

  return (
    <Stack
      component='ul'
      gap='sm'
      className={cx(styles.root, { [styles.frame]: props.type === 'frame' }, props.className)}
      dir='auto'
    >
      {props.items.map((item, itemIndex) => {
        const hintId = `${hintIdPrefix}-hint-${itemIndex}`

        return (
          <Box component='li' key={itemIndex}>
            <Checkbox
              checked={item.checked}
              disabled={props.disabled || item.disabled}
              onChange={(evt) => onChange(itemIndex, evt.currentTarget.checked)}
              // When there's a hint displayed, the label needs to be more prominent
              label={item.hint ? <strong>{item.label}</strong> : item.label}
              // Mantine doesn't set `aria-describedby` for `description`
              description={item.hint && <span id={hintId}>{item.hint}</span>}
              aria-describedby={item.hint ? hintId : undefined}
            />
          </Box>
        )
      })}
    </Stack>
  )
}
