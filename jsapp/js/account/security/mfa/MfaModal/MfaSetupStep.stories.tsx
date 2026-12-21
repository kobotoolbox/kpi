import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, userEvent, within } from 'storybook/test'
import { INCORRECT_CODE_MESSAGE, TOTP_URL } from '#/endpoints/mfa.mocks'
import MfaSetupStep from './MfaSetupStep'
import { allowFailingContrast, modalWidthDecorator } from './mfaStoryHelpers'

const meta: Meta<typeof MfaSetupStep> = {
  title: 'Features/MfaSetupStep',
  component: MfaSetupStep,
  decorators: [modalWidthDecorator],
  parameters: allowFailingContrast,
  args: {
    qrCodeUrl: TOTP_URL,
    codeLength: 6,
    isPasswordNeeded: true,
    errors: {},
    isPending: false,
    onSubmit: fn(),
  },
}

export default meta
type Story = StoryObj<typeof MfaSetupStep>

/** Next is always on, and the fields are checked when it's pressed */
export const Default: Story = {
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)

    await userEvent.click(canvas.getByRole('button', { name: 'Next' }))
    expect(canvas.getAllByText('Required field')).toHaveLength(2)
    expect(args.onSubmit).not.toHaveBeenCalled()

    await userEvent.type(canvas.getByLabelText('Code'), ' 123456 ')
    await userEvent.type(canvas.getByLabelText('Password'), 'secret')
    await userEvent.click(canvas.getByRole('button', { name: 'Next' }))
    expect(args.onSubmit).toHaveBeenCalledWith({ code: '123456', password: 'secret' })
  },
}

/** The typed code survives switching between the QR code and the key */
export const EnterKeyManually: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await userEvent.type(canvas.getByLabelText('Code'), '123')
    await userEvent.click(canvas.getByRole('button', { name: 'Enter key manually' }))
    expect(canvas.getByText('MFADEMOSECRET234')).toBeInTheDocument()

    await userEvent.click(canvas.getByRole('button', { name: 'Take me back to QR code' }))
    expect(canvas.queryByText('MFADEMOSECRET234')).not.toBeInTheDocument()
    expect(canvas.getByLabelText('Code')).toHaveValue('123')
  },
}

/** For SSO-only accounts, and for a retry once 2FA is on */
export const WithoutPassword: Story = {
  args: { isPasswordNeeded: false },
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    expect(canvas.queryByLabelText('Password')).not.toBeInTheDocument()

    await userEvent.type(canvas.getByLabelText('Code'), '123456')
    await userEvent.click(canvas.getByRole('button', { name: 'Next' }))
    expect(args.onSubmit).toHaveBeenCalledWith({ code: '123456', password: '' })
  },
}

export const WithServerErrors: Story = {
  args: { errors: { code: INCORRECT_CODE_MESSAGE, password: 'Incorrect password.' } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    expect(await canvas.findByText('Incorrect password.')).toBeInTheDocument()
    expect(canvas.getByText(INCORRECT_CODE_MESSAGE)).toBeInTheDocument()

    // Editing a field clears only its own error
    await userEvent.type(canvas.getByLabelText('Password'), 'x')
    expect(canvas.queryByText('Incorrect password.')).not.toBeInTheDocument()
    expect(canvas.getByText(INCORRECT_CODE_MESSAGE)).toBeInTheDocument()
  },
}
