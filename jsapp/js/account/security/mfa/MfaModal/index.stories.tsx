import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { toast } from 'react-hot-toast'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import type { Canvas } from '#/auth/authStoryHelpers'
import {
  BACKUP_CODES,
  INCORRECT_CODE_MESSAGE,
  type MfaMockState,
  TOTP_URL,
  VALID_CODE,
  VALID_PASSWORD,
  mfaDeactivateRefusedMock,
  mfaMocks,
  mfaPostCounterMock,
  mfaRecoveryCodesHiddenMock,
  mfaRecoveryCodesServerErrorMock,
} from '#/endpoints/mfa.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import ToasterConfig from '#/toasterConfig'
import MfaModal from '.'
import { allowFailingContrast } from './mfaStoryHelpers'

/** How the modal walks through its steps and talks to allauth. What each step shows is in its own stories. */

/** Shared by every story, reset before each */
const state: MfaMockState = { totp: null }

const meta: Meta<typeof MfaModal> = {
  title: 'Features/MfaModal',
  component: MfaModal,
  tags: ['!autodocs'],
  parameters: {
    ...allowFailingContrast,
    msw: { handlers: mfaMocks(state) },
  },
  args: { onClose: fn() },
  beforeEach: () => {
    state.totp = null
    // Toasts outlive a story, and one story checks there are none
    toast.remove()
  },
  decorators: [
    (Story) => (
      <>
        <ToasterConfig />
        <Story />
      </>
    ),
    queryClientDecorator,
  ],
}

export default meta
type Story = StoryObj<typeof MfaModal>

/** Mantine renders the modal in a portal, outside the story root */
function withinModal(canvasElement: HTMLElement) {
  return within(canvasElement.ownerDocument.body)
}

/** Types a code into the step currently showing and presses on */
async function submitCode(canvas: Canvas, code: string) {
  await userEvent.type(await canvas.findByRole('textbox'), code)
  await userEvent.click(canvas.getByRole('button', { name: 'Next' }))
}

async function typePassword(canvas: Canvas, password: string) {
  await userEvent.type(await canvas.findByLabelText('Password'), password)
}

/**
 * For SSO-only accounts. Until the session answers the modal assumes a password and requires it, so this waits for
 * the field to go before anything is pressed. A long timeout, as a slow CI runner can take over a second to answer.
 */
async function waitForNoPasswordField(canvas: Canvas) {
  await canvas.findByRole('textbox')
  await waitFor(() => expect(canvas.queryByLabelText('Password')).not.toBeInTheDocument(), { timeout: 5000 })
}

async function expectBackupCodes(canvas: Canvas) {
  for (const code of BACKUP_CODES) {
    expect(await canvas.findByText(code)).toBeInTheDocument()
  }
}

/** Turning 2FA on */
export const ConfirmNewSetup: Story = {
  args: { modalType: 'activate', qrCodeUrl: TOTP_URL },
  play: async ({ canvasElement, args }) => {
    const canvas = withinModal(canvasElement)
    expect(await canvas.findByRole('button', { name: 'Close' })).toBeInTheDocument()

    await typePassword(canvas, VALID_PASSWORD)
    await submitCode(canvas, VALID_CODE)

    await expectBackupCodes(canvas)
    // The codes show only once, so only the step itself may close the modal
    expect(canvas.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument()
    expect(args.onClose).not.toHaveBeenCalled()
  },
}

let activationCount = 0
let reauthenticationCount = 0

/** 2FA went on but the codes didn't load. The retry takes a new token and never activates twice */
export const ConfirmRetriesRecoveryCodes: Story = {
  args: { modalType: 'activate', qrCodeUrl: TOTP_URL },
  parameters: {
    msw: {
      handlers: [
        mfaPostCounterMock('activate', () => activationCount++),
        mfaPostCounterMock('mfaReauthenticate', () => reauthenticationCount++),
        mfaRecoveryCodesServerErrorMock({ once: true }),
        ...mfaMocks(state),
      ],
    },
  },
  beforeEach: () => {
    activationCount = 0
    reauthenticationCount = 0
  },
  play: async ({ canvasElement }) => {
    const canvas = withinModal(canvasElement)

    await typePassword(canvas, VALID_PASSWORD)
    await submitCode(canvas, VALID_CODE)
    expect(await canvas.findByText(/Enter a new token to see your recovery codes/)).toBeInTheDocument()
    expect(state.totp).not.toBeNull()
    // The spent token is gone, and the password isn't asked again
    expect(canvas.getByRole('textbox')).toHaveValue('')
    expect(canvas.queryByLabelText('Password')).not.toBeInTheDocument()

    await submitCode(canvas, VALID_CODE)

    await expectBackupCodes(canvas)
    expect(activationCount).toBe(1)
    expect(reauthenticationCount).toBe(1)
  },
}

let generationCount = 0

/** Codes kept from the old 2FA system can't be shown, so a new setup gets new ones */
export const ConfirmReplacesHiddenRecoveryCodes: Story = {
  args: { modalType: 'activate', qrCodeUrl: TOTP_URL },
  parameters: {
    msw: {
      handlers: [
        mfaRecoveryCodesHiddenMock(),
        mfaPostCounterMock('recoveryCodes', () => generationCount++),
        ...mfaMocks(state),
      ],
    },
  },
  beforeEach: () => {
    generationCount = 0
  },
  play: async ({ canvasElement }) => {
    const canvas = withinModal(canvasElement)

    await typePassword(canvas, VALID_PASSWORD)
    await submitCode(canvas, VALID_CODE)

    await expectBackupCodes(canvas)
    expect(generationCount).toBe(1)
  },
}

export const ConfirmRejectsBadPassword: Story = {
  args: { modalType: 'activate', qrCodeUrl: TOTP_URL },
  play: async ({ canvasElement }) => {
    const canvas = withinModal(canvasElement)

    await typePassword(canvas, 'wrong password')
    await submitCode(canvas, VALID_CODE)

    expect(await canvas.findByText('Incorrect password.')).toBeInTheDocument()
    expect(state.totp).toBeNull()
  },
}

/** SSO-only accounts have no password, and allauth lets them through without one */
export const ConfirmWithoutPassword: Story = {
  args: { modalType: 'activate', qrCodeUrl: TOTP_URL },
  parameters: { msw: { handlers: mfaMocks(state, { hasUsablePassword: false }) } },
  play: async ({ canvasElement }) => {
    const canvas = withinModal(canvasElement)

    await waitForNoPasswordField(canvas)
    await submitCode(canvas, VALID_CODE)

    await expectBackupCodes(canvas)
  },
}

/** Deletes the old setup, then walks on to a new one without closing */
export const ReconfigureContinuesToNewSetup: Story = {
  args: { modalType: 'reconfigure' },
  play: async ({ canvasElement, args }) => {
    const canvas = withinModal(canvasElement)

    await userEvent.click(await canvas.findByRole('button', { name: 'Next' }))
    await submitCode(canvas, VALID_CODE)

    // The modal opened without a QR code, so this secret can only come from the new setup
    await userEvent.click(await canvas.findByRole('button', { name: 'Enter key manually' }))
    expect(await canvas.findByText('MFADEMOSECRET234')).toBeInTheDocument()

    await typePassword(canvas, VALID_PASSWORD)
    await submitCode(canvas, VALID_CODE)

    await expectBackupCodes(canvas)
    expect(args.onClose).not.toHaveBeenCalled()
  },
}

export const RegenerateShowsNewCodes: Story = {
  args: { modalType: 'regenerate' },
  play: async ({ canvasElement }) => {
    const canvas = withinModal(canvasElement)

    await userEvent.click(await canvas.findByRole('button', { name: 'Next' }))
    await submitCode(canvas, VALID_CODE)

    await expectBackupCodes(canvas)
  },
}

export const DeactivateCloses: Story = {
  args: { modalType: 'deactivate' },
  play: async ({ canvasElement, args }) => {
    await submitCode(withinModal(canvasElement), VALID_CODE)

    await waitFor(() => expect(args.onClose).toHaveBeenCalled())
  },
}

export const DeactivateRejectsBadCode: Story = {
  args: { modalType: 'deactivate' },
  play: async ({ canvasElement, args }) => {
    const canvas = withinModal(canvasElement)

    await submitCode(canvas, '000000')

    // By the field only, no toast
    expect(await canvas.findAllByText(INCORRECT_CODE_MESSAGE)).toHaveLength(1)
    expect(args.onClose).not.toHaveBeenCalled()
  },
}

export const DeactivateRefusedForSuperuser: Story = {
  args: { modalType: 'deactivate' },
  parameters: { msw: { handlers: [mfaDeactivateRefusedMock(), ...mfaMocks(state)] } },
  play: async ({ canvasElement, args }) => {
    const canvas = withinModal(canvasElement)

    await submitCode(canvas, VALID_CODE)

    expect(await canvas.findByText('You cannot deactivate two-factor authentication.')).toBeInTheDocument()
    expect(args.onClose).not.toHaveBeenCalled()
  },
}
