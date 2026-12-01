import { type MantineSize, Stack } from '@mantine/core'
import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, within } from 'storybook/test'
import CheckboxNew from './CheckboxNew'

const SIZES: MantineSize[] = ['xs', 'sm', 'md', 'lg', 'xl']

type Story = StoryObj<typeof CheckboxNew>

const meta: Meta<typeof CheckboxNew> = {
  title: 'Design system/CheckboxNew',
  component: CheckboxNew,
  args: { label: 'I agree with the Terms of Service' },
}

export default meta

export const Default: Story = {}

/** The asterisk stays out of the accessible name, screen readers get `required` from the input. */
export const Required: Story = {
  args: { required: true },
}

export const RequiredWithoutAsterisk: Story = {
  args: { required: true, withAsterisk: false },
  play: async ({ canvasElement }) => {
    expect(within(canvasElement).queryByText('*')).not.toBeInTheDocument()
  },
}

/** Every size at once, required so the asterisk shows too. Chromatic catches size changes. */
export const AllSizes: Story = {
  render: () => (
    <Stack gap='md'>
      {SIZES.map((size) => (
        <CheckboxNew key={size} size={size} label={`Size ${size}`} required />
      ))}
    </Stack>
  ),
}
