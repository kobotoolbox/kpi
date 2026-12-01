import { Box, Checkbox, Divider, Group, Stack } from '@mantine/core'
import cx from 'classnames'
import { type ReactNode, useId } from 'react'
import ButtonNew from '#/components/common/ButtonNew'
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
  /** Displayed above the list. */
  label?: ReactNode
  /** Adds "Select all" and "Deselect all" buttons above the list. */
  hasBulkSelect?: boolean
  /** Fixed height of the list. It scrolls, while label and buttons stay visible. */
  listHeight?: number
}

interface BulkSelectButtonProps {
  isDisabled: boolean
  onClick: () => void
  children: ReactNode
}

/** Uses `aria-disabled`, not `disabled`, so the clicked button keeps keyboard focus. */
function BulkSelectButton(props: BulkSelectButtonProps) {
  return (
    <ButtonNew
      variant='light'
      size='sm'
      data-disabled={props.isDisabled || undefined}
      aria-disabled={props.isDisabled || undefined}
      onClick={() => !props.isDisabled && props.onClick()}
    >
      {props.children}
    </ButtonNew>
  )
}

/**
 * A MultiCheckbox generic component.
 */
export default function MultiCheckbox(props: MultiCheckboxProps) {
  const labelId = useId()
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

  /** Disabled items keep their state. */
  function setAllChecked(isChecked: boolean) {
    props.onChange(props.items.map((item) => (item.disabled ? item : { ...item, checked: isChecked })))
  }

  // Bulk buttons only look at items the user can change
  const changeableItems = props.disabled ? [] : props.items.filter((item) => !item.disabled)
  const isAllChecked = changeableItems.every((item) => item.checked)
  const isNoneChecked = !changeableItems.some((item) => item.checked)

  return (
    <Stack gap='xs' className={cx(styles.root, props.className)}>
      {(props.label || props.hasBulkSelect) && (
        <Group justify='space-between' gap='xs'>
          {props.label && <Box id={labelId}>{props.label}</Box>}

          {props.hasBulkSelect && (
            <Group gap='xs' wrap='nowrap' ml='auto'>
              <BulkSelectButton isDisabled={isAllChecked} onClick={() => setAllChecked(true)}>
                {t('Select all')}
              </BulkSelectButton>

              <Divider orientation='vertical' />

              <BulkSelectButton isDisabled={isNoneChecked} onClick={() => setAllChecked(false)}>
                {t('Deselect all')}
              </BulkSelectButton>
            </Group>
          )}
        </Group>
      )}

      <Stack
        component='ul'
        aria-labelledby={props.label ? labelId : undefined}
        gap='sm'
        h={props.listHeight}
        className={cx(styles.list, { [styles.frame]: props.type === 'frame' })}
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
    </Stack>
  )
}
