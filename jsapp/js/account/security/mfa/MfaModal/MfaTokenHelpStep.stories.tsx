import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, userEvent, within } from 'storybook/test'
import { environmentResponse } from '#/endpoints/environment.mocks'
import MfaTokenHelpStep from './MfaTokenHelpStep'
import { allowFailingContrast, modalWidthDecorator } from './mfaStoryHelpers'

const meta: Meta<typeof MfaTokenHelpStep> = {
  title: 'Features/MfaTokenHelpStep',
  component: MfaTokenHelpStep,
  decorators: [modalWidthDecorator],
  parameters: allowFailingContrast,
  args: { helpText: environmentResponse.mfa_localized_help_text, onBack: fn(), onClose: fn() },
}

export default meta
type Story = StoryObj<typeof MfaTokenHelpStep>

export const Default: Story = {
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    expect(canvas.getByRole('link', { name: 'support@kobo.local' })).toBeInTheDocument()

    await userEvent.click(canvas.getByRole('button', { name: 'Back' }))
    expect(args.onBack).toHaveBeenCalled()

    await userEvent.click(canvas.getByRole('button', { name: 'OK' }))
    expect(args.onClose).toHaveBeenCalled()
  },
}
