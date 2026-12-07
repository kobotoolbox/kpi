import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { fn } from 'storybook/test'
import OwnershipTransferInProgressAlert from './OwnershipTransferInProgressAlert'

/**
 * Who sees it and until when is tested in `ownershipTransferInProgress.tests.ts`. This is a preview of both variants.
 */
const meta: Meta<typeof OwnershipTransferInProgressAlert> = {
  title: 'Features/OwnershipTransferInProgressAlert',
  component: OwnershipTransferInProgressAlert,
  tags: ['!autodocs'],
  args: {
    isRecipient: true,
    teamName: 'Field Research Collective',
    otherUsername: 'ada',
    onClose: fn(),
  },
}

export default meta

export const Default: StoryObj<typeof OwnershipTransferInProgressAlert> = {}
