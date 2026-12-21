import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, userEvent, within } from 'storybook/test'
import { BACKUP_CODES } from '#/endpoints/mfa.mocks'
import MfaRecoveryCodesStep from './MfaRecoveryCodesStep'
import { allowFailingContrast, modalWidthDecorator } from './mfaStoryHelpers'

const meta: Meta<typeof MfaRecoveryCodesStep> = {
  title: 'Features/MfaRecoveryCodesStep',
  component: MfaRecoveryCodesStep,
  decorators: [modalWidthDecorator],
  parameters: allowFailingContrast,
  args: { codes: BACKUP_CODES, onDownload: fn(), onDone: fn() },
}

export default meta
type Story = StoryObj<typeof MfaRecoveryCodesStep>

/** "I saved my codes" waits for a download */
export const Default: Story = {
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    expect(canvas.getAllByRole('listitem').map((item) => item.textContent)).toEqual(BACKUP_CODES)
    expect(canvas.getByRole('button', { name: 'I saved my codes' })).toBeDisabled()

    await userEvent.click(canvas.getByRole('button', { name: 'Download codes' }))
    expect(args.onDownload).toHaveBeenCalled()

    await userEvent.click(canvas.getByRole('button', { name: 'I saved my codes' }))
    expect(args.onDone).toHaveBeenCalled()
  },
}
