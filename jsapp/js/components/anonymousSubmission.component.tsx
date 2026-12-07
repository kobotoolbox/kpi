import { Group, Switch } from '@mantine/core'

interface AnonymousSubmissionProps {
  checked: boolean
  disabled: boolean
  /** Saving a change. The switch stays enabled, so keyboard focus isn't lost. */
  isPending?: boolean
  onChange: (isChecked: boolean) => void
}

export default function AnonymousSubmission(props: AnonymousSubmissionProps) {
  return (
    <Group gap='xs'>
      <Switch
        checked={props.checked}
        disabled={props.disabled}
        aria-busy={props.isPending}
        onChange={(event) => props.onChange(event.currentTarget.checked)}
        label={t('Allow submissions to this form without a username and password')}
      />
    </Group>
  )
}
