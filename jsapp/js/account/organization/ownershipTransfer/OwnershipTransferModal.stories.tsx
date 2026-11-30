import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import {
  OWNERSHIP_TRANSFER_ORG_ID,
  OWNERSHIP_TRANSFER_UID,
  ownershipTransferAcceptForbiddenMock,
  ownershipTransferAcceptMock,
  ownershipTransferAcceptNotPendingMock,
  ownershipTransferAcceptServerErrorMock,
  ownershipTransferRetrieveMock,
  ownershipTransferRetrieveNotFoundMock,
  ownershipTransferRetrieveServerErrorMock,
} from '#/endpoints/organizationOwnershipTransfers.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import OwnershipTransferModal from './OwnershipTransferModal'

/**
 * Shown to the recipient of a team ownership transfer request, so they can accept or decline it.
 */

const PENDING_TITLE = 'Accept Field Research Collective ownership transfer'
const INACCESSIBLE_TITLE = 'Ownership transfer request not found'
const UNAVAILABLE_TITLE = 'Ownership transfer request unavailable'
const LOAD_FAILED_TITLE = 'Unable to load ownership transfer request'

/** Mantine renders the modal into a portal, outside the canvas */
const findDialog = async (name: string) => within(await within(document.body).findByRole('dialog', { name }))

const meta: Meta<typeof OwnershipTransferModal> = {
  title: 'Features/OwnershipTransferModal',
  component: OwnershipTransferModal,
  tags: ['!autodocs'],
  args: {
    orgId: OWNERSHIP_TRANSFER_ORG_ID,
    transferUid: OWNERSHIP_TRANSFER_UID,
    opened: true,
    onClose: fn(),
  },
  parameters: {
    // TODO: Kobo's buttons fail color contrast, see ResendVerificationLink.stories.tsx
    a11y: { config: { rules: [{ id: 'color-contrast', enabled: false }] } },
    msw: { handlers: [ownershipTransferRetrieveMock(), ownershipTransferAcceptMock()] },
  },
  decorators: [queryClientDecorator],
}

export default meta
type Story = StoryObj<typeof OwnershipTransferModal>

/** A pending transfer, so the recipient can respond. */
export const Pending: Story = {
  play: async () => {
    const dialog = await findDialog(PENDING_TITLE)
    expect(dialog.getByRole('button', { name: 'Decline' })).toBeEnabled()
    expect(dialog.getByRole('button', { name: 'Accept transfer' })).toBeEnabled()
  },
}

/** The API won't return the transfer, e.g. because the user is signed in to the wrong account. */
export const Inaccessible: Story = {
  parameters: { msw: { handlers: [ownershipTransferRetrieveNotFoundMock()] } },
  play: async () => {
    const dialog = await findDialog(INACCESSIBLE_TITLE)
    expect(dialog.getByRole('button', { name: 'Sign out' })).toBeInTheDocument()
  },
}

/** Loading failed for a reason that may go away, so the user can retry. */
export const LoadFailed: Story = {
  parameters: { msw: { handlers: [ownershipTransferRetrieveServerErrorMock()] } },
  play: async () => {
    const dialog = await findDialog(LOAD_FAILED_TITLE)
    expect(dialog.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  },
}

/** The transfer exists, but isn't pending anymore. */
export const NoLongerAvailable: Story = {
  parameters: {
    msw: { handlers: [ownershipTransferRetrieveMock({ status: OrganizationOwnershipTransferStatusEnum.expired })] },
  },
  play: async () => {
    const dialog = await findDialog(UNAVAILABLE_TITLE)
    expect(dialog.queryByRole('button', { name: 'Accept transfer' })).not.toBeInTheDocument()
  },
}

/** Accepting closes the modal, and the content stays put while it fades out. */
export const AcceptSucceeds: Story = {
  play: async ({ args }) => {
    const dialog = await findDialog(PENDING_TITLE)
    await userEvent.click(dialog.getByRole('button', { name: 'Accept transfer' }))

    await waitFor(() => expect(args.onClose).toHaveBeenCalled())
    // The cache now holds the accepted transfer, but the content must stay put until the parent closes the modal.
    expect(within(document.body).getByRole('dialog', { name: PENDING_TITLE })).toBeInTheDocument()
  },
}

/** The transfer was cancelled or expired after loading, so the backend refuses. */
export const AcceptNotPending: Story = {
  parameters: { msw: { handlers: [ownershipTransferRetrieveMock(), ownershipTransferAcceptNotPendingMock()] } },
  play: async ({ args }) => {
    const dialog = await findDialog(PENDING_TITLE)
    await userEvent.click(dialog.getByRole('button', { name: 'Accept transfer' }))

    await findDialog(UNAVAILABLE_TITLE)
    expect(args.onClose).not.toHaveBeenCalled()
  },
}

/** The sender can load the transfer, but only finds out it isn't theirs to accept when they try. */
export const AcceptBySender: Story = {
  parameters: { msw: { handlers: [ownershipTransferRetrieveMock(), ownershipTransferAcceptForbiddenMock()] } },
  play: async () => {
    const dialog = await findDialog(PENDING_TITLE)
    await userEvent.click(dialog.getByRole('button', { name: 'Accept transfer' }))

    const inaccessibleDialog = await findDialog(INACCESSIBLE_TITLE)
    expect(inaccessibleDialog.getByRole('button', { name: 'Sign out' })).toBeInTheDocument()
  },
}

/** A server failure doesn't mean the transfer is gone, so the user can try again. */
export const AcceptServerError: Story = {
  parameters: { msw: { handlers: [ownershipTransferRetrieveMock(), ownershipTransferAcceptServerErrorMock()] } },
  play: async () => {
    const dialog = await findDialog(PENDING_TITLE)
    await userEvent.click(dialog.getByRole('button', { name: 'Accept transfer' }))

    await dialog.findByText('Something went wrong. Please try again.')
    expect(dialog.getByRole('button', { name: 'Accept transfer' })).toBeEnabled()
  },
}
