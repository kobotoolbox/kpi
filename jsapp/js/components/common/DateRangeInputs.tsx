import { Group } from '@mantine/core'
import { useId } from 'react'
import DatePickerInput, { type DatePickerInputProps } from './DatePickerInput'

interface InlineDatePickerProps extends Omit<DatePickerInputProps, 'label'> {
  label: string
}

/** Picker with its label on the left. */
function InlineDatePicker({ label, ...props }: InlineDatePickerProps) {
  const id = useId()

  return (
    <Group gap='xs' wrap='nowrap'>
      <span id={`${id}-label`}>{label}</span>
      <DatePickerInput
        {...props}
        id={id}
        // Label plus the button's text, so screen readers read the date too. `DatePickerInput` adds `-target` to id.
        aria-labelledby={`${id}-label ${id}-target`}
        placeholder={t('Select date')}
        clearable
        // Fits the longest date in all our interface languages, so picking one doesn't resize the field.
        miw={176}
      />
    </Group>
  )
}

interface DateRangeInputsProps {
  /** `YYYY-MM-DD`, or an empty string for no start date. */
  startDate: string
  /** `YYYY-MM-DD`, or an empty string for no end date. */
  endDate: string
  onStartDateChange: (startDate: string) => void
  onEndDateChange: (endDate: string) => void
  disabled?: boolean
}

/** "Between [start] and [end]". Either date can be left empty, for an open-ended range. */
export default function DateRangeInputs(props: DateRangeInputsProps) {
  return (
    <Group gap='xs'>
      <InlineDatePicker
        label={t('Between')}
        disabled={props.disabled}
        value={props.startDate || null}
        maxDate={props.endDate || undefined}
        onChange={(date) => props.onStartDateChange(date ?? '')}
      />
      <InlineDatePicker
        label={t('and')}
        disabled={props.disabled}
        value={props.endDate || null}
        minDate={props.startDate || undefined}
        onChange={(date) => props.onEndDateChange(date ?? '')}
      />
    </Group>
  )
}
