import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, userEvent, within } from 'storybook/test'
import MfaDisclaimerStep from './MfaDisclaimerStep'
import { allowFailingContrast, modalWidthDecorator } from './mfaStoryHelpers'

const meta: Meta<typeof MfaDisclaimerStep> = {
  title: 'Features/MfaDisclaimerStep',
  component: MfaDisclaimerStep,
  decorators: [modalWidthDecorator],
  parameters: allowFailingContrast,
  args: { isRegenerating: false, onNext: fn() },
}

export default meta
type Story = StoryObj<typeof MfaDisclaimerStep>

export const Reconfigure: Story = {
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    expect(canvas.getByText(/you'll be prompted to configure it again/)).toBeInTheDocument()

    await userEvent.click(canvas.getByRole('button', { name: 'Next' }))
    expect(args.onNext).toHaveBeenCalled()
  },
}

export const Regenerate: Story = {
  args: { isRegenerating: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    expect(canvas.getByText(/invalidate any previously generated codes/)).toBeInTheDocument()
    expect(canvas.queryByText(/you'll be prompted to configure it again/)).not.toBeInTheDocument()
  },
}
