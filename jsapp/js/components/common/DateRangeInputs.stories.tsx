import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { useArgs } from 'storybook/preview-api'
import { expect, userEvent, within } from 'storybook/test'
import DateRangeInputs from './DateRangeInputs'

const meta: Meta<typeof DateRangeInputs> = {
  title: 'Design system/DateRangeInputs',
  component: DateRangeInputs,
  tags: ['!autodocs'],
  args: {
    // Fixed dates, so the calendars don't follow today's date.
    startDate: '2026-11-05',
    endDate: '2026-11-20',
  },
  // `updateArgs` clears `fn()` spies, so plays check the fields instead.
  render: function Render(args) {
    const [, updateArgs] = useArgs()
    return (
      <DateRangeInputs
        {...args}
        onStartDateChange={(startDate) => updateArgs({ startDate })}
        onEndDateChange={(endDate) => updateArgs({ endDate })}
      />
    )
  },
}
export default meta

type Story = StoryObj<typeof DateRangeInputs>

export const Primary: Story = {}

export const Empty: Story = {
  args: { startDate: '', endDate: '' },
}

export const Disabled: Story = {
  args: { disabled: true },
}

export const PickingDates: Story = {
  // A calendar sometimes reopens after the play, and Mantine's calendar fails a11y checks.
  parameters: { a11y: { context: { exclude: ['[data-dates-dropdown]'] } } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    // The dropdown renders in a portal, outside of the canvas.
    const body = within(document.body)

    // Wait for the lazy chunk to replace the read-only fallback.
    await userEvent.click(await canvas.findByRole('button', { name: 'and Nov 20, 2026' }))
    await expect(await body.findByRole('button', { name: '4 November 2026' })).toBeDisabled()
    await userEvent.click(body.getByRole('button', { name: '25 November 2026' }))

    await userEvent.click(await canvas.findByRole('button', { name: 'Between Nov 5, 2026' }))
    await expect(await body.findByRole('button', { name: '26 November 2026' })).toBeDisabled()
    await userEvent.click(body.getByRole('button', { name: '25 November 2026' }))
    await expect(await canvas.findByRole('button', { name: 'Between Nov 25, 2026' })).toBeInTheDocument()
    await expect(canvas.getByRole('button', { name: 'and Nov 25, 2026' })).toBeInTheDocument()

    await userEvent.click(canvas.getAllByRole('button', { name: 'Clear' })[0])
    await expect(await canvas.findByRole('button', { name: 'Between Select date' })).toBeInTheDocument()
  },
}
