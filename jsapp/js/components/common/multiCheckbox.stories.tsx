import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { useArgs } from 'storybook/preview-api'
import MultiCheckbox, { type MultiCheckboxItem } from './multiCheckbox'

const items: MultiCheckboxItem[] = [
  { label: 'I am a checkbox', checked: false },
  { label: 'I am a checked checkbox', checked: true },
  { label: 'I am a checkbox with a hint', checked: false, hint: 'Some extra explanation' },
  { label: 'I am a disabled checkbox', checked: false, disabled: true },
  { label: 'I am a disabled checked checkbox', checked: true, disabled: true },
]

const meta: Meta<typeof MultiCheckbox> = {
  title: 'Design system/MultiCheckbox',
  component: MultiCheckbox,
  args: { type: 'bare', items },
  // Clicks update the args, so the list stays in sync with Controls
  render: function Render(args) {
    const [, updateArgs] = useArgs()
    return <MultiCheckbox {...args} onChange={(newItems) => updateArgs({ items: newItems })} />
  },
}

export default meta

type Story = StoryObj<typeof MultiCheckbox>

export const Bare: Story = {}

export const Frame: Story = {
  args: { type: 'frame' },
}

export const Disabled: Story = {
  args: { disabled: true },
  parameters: { a11y: { config: { rules: [{ id: 'color-contrast', enabled: false }] } } },
}
