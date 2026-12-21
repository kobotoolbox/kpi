import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, userEvent, within } from 'storybook/test'
import { INCORRECT_CODE_MESSAGE } from '#/endpoints/mfa.mocks'
import MfaTokenStep from './MfaTokenStep'
import { allowFailingContrast, modalWidthDecorator } from './mfaStoryHelpers'

const meta: Meta<typeof MfaTokenStep> = {
  title: 'Features/MfaTokenStep',
  component: MfaTokenStep,
  decorators: [modalWidthDecorator],
  parameters: allowFailingContrast,
  args: {
    codeLength: 6,
    isRegenerating: false,
    errors: {},
    isPending: false,
    onSubmit: fn(),
    onShowHelp: fn(),
  },
}

export default meta
type Story = StoryObj<typeof MfaTokenStep>

/** Next is always on, and the code is checked when it's pressed */
export const Deactivate: Story = {
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    expect(canvas.getByText(/to deactivate two-factor authentication/)).toBeInTheDocument()

    await userEvent.click(canvas.getByRole('button', { name: 'Next' }))
    expect(canvas.getByText('Required field')).toBeInTheDocument()
    expect(args.onSubmit).not.toHaveBeenCalled()

    await userEvent.type(canvas.getByLabelText('Code'), ' 123456 ')
    await userEvent.click(canvas.getByRole('button', { name: 'Next' }))
    expect(args.onSubmit).toHaveBeenCalledWith('123456')

    await userEvent.click(canvas.getByRole('button', { name: 'Problems with your token?' }))
    expect(args.onShowHelp).toHaveBeenCalled()
  },
}

export const Regenerate: Story = {
  args: { isRegenerating: true },
  play: async ({ canvasElement }) => {
    expect(within(canvasElement).getByText(/to regenerate your backup codes/)).toBeInTheDocument()
  },
}

export const WithServerError: Story = {
  args: { errors: { code: INCORRECT_CODE_MESSAGE } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    expect(await canvas.findByText(INCORRECT_CODE_MESSAGE)).toBeInTheDocument()

    // A new attempt clears it
    await userEvent.type(canvas.getByLabelText('Code'), '1')
    expect(canvas.queryByText(INCORRECT_CODE_MESSAGE)).not.toBeInTheDocument()
  },
}
