import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { useQueryClient } from '@tanstack/react-query'
import { type ComponentProps, useState } from 'react'
import { useArgs } from 'storybook/preview-api'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import { getOrganizationsOwnershipTransfersRetrieveQueryKey } from '#/api/react-query/user-team-organization-usage'
import ButtonNew from '#/components/common/ButtonNew'
import {
  OWNERSHIP_TRANSFER_ORG_ID,
  OWNERSHIP_TRANSFER_UID,
  type OwnershipTransferScenario,
  ownershipTransferAcceptForbiddenMock,
  ownershipTransferAcceptMock,
  ownershipTransferAcceptNotPendingMock,
  ownershipTransferAcceptServerErrorMock,
  ownershipTransferRetrieveMock,
  ownershipTransferRetrieveNotFoundMock,
  ownershipTransferRetrieveServerErrorMock,
  ownershipTransferScenarioMocks,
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

type DefaultStoryArgs = ComponentProps<typeof OwnershipTransferModal> & {
  loadResponse: OwnershipTransferScenario['load']
  transferStatus: OwnershipTransferScenario['status']
  responseResult: OwnershipTransferScenario['response']
}

/**
 * MSW handlers are fixed per story, so they read the scenario from here, and the Default story's render keeps it in sync
 * with the controls.
 */
let currentScenario: OwnershipTransferScenario = {
  load: 'succeeds',
  status: OrganizationOwnershipTransferStatusEnum.pending,
  response: 'succeeds',
}

/**
 * The controls set how the API answers, so you can click through the modal yourself and see every state. Changing a
 * control starts over from a fresh load, and "Open modal" brings the modal back after it closes.
 */
export const Default: StoryObj<DefaultStoryArgs> = {
  args: {
    loadResponse: 'succeeds',
    transferStatus: OrganizationOwnershipTransferStatusEnum.pending,
    responseResult: 'succeeds',
  },
  argTypes: {
    loadResponse: {
      description: 'How loading the transfer goes',
      control: 'select',
      options: ['succeeds', 'not found (404)', 'server error (500)', 'never responds'],
    },
    transferStatus: {
      description: 'Status of the loaded transfer',
      control: 'select',
      options: Object.values(OrganizationOwnershipTransferStatusEnum),
    },
    responseResult: {
      description: 'How accepting or declining goes',
      control: 'select',
      options: ['succeeds', 'not pending (400)', 'not the recipient (403)', 'server error (500)'],
    },
    orgId: { table: { disable: true } },
    transferUid: { table: { disable: true } },
  },
  parameters: { msw: { handlers: ownershipTransferScenarioMocks(() => currentScenario) } },
  render: function Render({ loadResponse, transferStatus, responseResult, ...args }) {
    const [, updateArgs] = useArgs<DefaultStoryArgs>()
    currentScenario = { load: loadResponse, status: transferStatus, response: responseResult }

    return (
      <ScenarioModal
        {...args}
        scenarioKey={`${loadResponse}|${transferStatus}|${responseResult}`}
        onOpen={() => updateArgs({ opened: true })}
        onClose={() => {
          args.onClose()
          updateArgs({ opened: false })
        }}
      />
    )
  },
}

/**
 * Starts the modal over on every opening and whenever the scenario changes, by dropping the cached transfer and
 * remounting the modal. The mocks don't remember responses, so anything left over from a previous response or
 * scenario would briefly disagree with what they load.
 *
 * This is a component of its own, because the story's render runs outside the decorator's `QueryClientProvider`.
 */
function ScenarioModal({
  scenarioKey,
  onOpen,
  ...props
}: ComponentProps<typeof OwnershipTransferModal> & { scenarioKey: string; onOpen: () => void }) {
  const queryClient = useQueryClient()
  const [openingCount, setOpeningCount] = useState(0)

  // Runs before the remounted modal reads the cache, since changing either value changes its key.
  const removeTransfer = () =>
    queryClient.removeQueries({
      queryKey: getOrganizationsOwnershipTransfersRetrieveQueryKey(props.orgId, props.transferUid),
    })
  const [lastScenarioKey, setLastScenarioKey] = useState(scenarioKey)
  if (scenarioKey !== lastScenarioKey) {
    removeTransfer()
    setLastScenarioKey(scenarioKey)
  }

  return (
    <>
      <ButtonNew
        onClick={() => {
          removeTransfer()
          setOpeningCount((count) => count + 1)
          onOpen()
        }}
      >
        {t('Open modal')}
      </ButtonNew>
      <OwnershipTransferModal key={`${scenarioKey}|${openingCount}`} {...props} />
    </>
  )
}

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
