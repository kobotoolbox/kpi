import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { useQueryClient } from '@tanstack/react-query'
import { type ComponentProps, useState } from 'react'
import { useArgs } from 'storybook/preview-api'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import { getOrganizationsOwnershipTransfersRetrieveQueryKey } from '#/api/react-query/user-team-organization-usage'
import ButtonNew from '#/components/common/ButtonNew'
import { sessionAuthenticatedMock } from '#/endpoints/allauth.mocks'
import { meMockResponse } from '#/endpoints/me.mocks'
import {
  OWNERSHIP_TRANSFER_ORG_ID,
  OWNERSHIP_TRANSFER_UID,
  type OwnershipTransferScenario,
  ownershipTransferAcceptMock,
  ownershipTransferAcceptServerErrorMock,
  ownershipTransferRetrieveMock,
  ownershipTransferRetrieveNotFoundMock,
  ownershipTransferScenarioMocks,
} from '#/endpoints/organizationOwnershipTransfers.mocks'
import { stripeCustomerPortalMock, stripePlanSubscriptionsMock } from '#/endpoints/stripeBilling.mocks'
import { seedEnvStore } from '#/envStore.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import AcceptOwnershipTransferModal from '.'

/**
 * Which state shows when is tested in `acceptModalState.tests.ts`. Stories here are previews of each state,
 * plus a few that check the API's answers to accepting actually reach that decision.
 */

/** Mantine renders the modal into a portal, outside the canvas */
const findDialog = async () => within(await within(document.body).findByRole('dialog'))

/** Waits past loading - only the pending state has this button */
const findPendingDialog = async () => {
  const dialog = await findDialog()
  await dialog.findByRole('button', { name: 'Accept transfer' })
  return dialog
}

/** Signed in as the transfer mocks' user, so the modal can tell sender from recipient */
const signedInAsMeMock = sessionAuthenticatedMock({ username: meMockResponse.username })

const meta: Meta<typeof AcceptOwnershipTransferModal> = {
  title: 'Features/AcceptOwnershipTransferModal',
  component: AcceptOwnershipTransferModal,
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
type Story = StoryObj<typeof AcceptOwnershipTransferModal>

type DefaultStoryArgs = ComponentProps<typeof AcceptOwnershipTransferModal> & {
  loadResponse: OwnershipTransferScenario['load']
  transferStatus: OwnershipTransferScenario['status']
  openedBy: OwnershipTransferScenario['openedBy']
  responseResult: OwnershipTransferScenario['response']
}

/**
 * MSW handlers are fixed per story, so they read the scenario from here, and the Default story's render keeps it in sync
 * with the controls.
 */
let currentScenario: OwnershipTransferScenario = {
  load: 'succeeds',
  status: OrganizationOwnershipTransferStatusEnum.pending,
  openedBy: 'recipient',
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
    openedBy: 'recipient',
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
    openedBy: {
      description: 'Whether the signed-in user is the recipient or the sender',
      control: 'inline-radio',
      options: ['recipient', 'sender'],
    },
    responseResult: {
      description: 'How accepting or declining goes',
      control: 'select',
      options: ['succeeds', 'not pending (400)', 'not the recipient (403)', 'server error (500)'],
    },
    orgId: { table: { disable: true } },
    transferUid: { table: { disable: true } },
  },
  parameters: { msw: { handlers: [signedInAsMeMock, ...ownershipTransferScenarioMocks(() => currentScenario)] } },
  render: function Render({ loadResponse, transferStatus, openedBy, responseResult, ...args }) {
    const [, updateArgs] = useArgs<DefaultStoryArgs>()
    currentScenario = { load: loadResponse, status: transferStatus, openedBy, response: responseResult }

    return (
      <ScenarioModal
        {...args}
        scenarioKey={`${loadResponse}|${transferStatus}|${openedBy}|${responseResult}`}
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
}: ComponentProps<typeof AcceptOwnershipTransferModal> & { scenarioKey: string; onOpen: () => void }) {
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
      <AcceptOwnershipTransferModal key={`${scenarioKey}|${openingCount}`} {...props} />
    </>
  )
}

/** A pending transfer, so the recipient can respond. */
export const Pending: Story = {
  play: async () => {
    await findPendingDialog()
  },
}

/** The sender opened their own request, which only the recipient can respond to. */
export const SentByCurrentUser: Story = {
  parameters: {
    msw: {
      handlers: [
        signedInAsMeMock,
        ownershipTransferRetrieveMock({ sender: meMockResponse.username, recipient: 'grace' }),
      ],
    },
  },
  play: async () => {
    const dialog = await findDialog()
    await dialog.findByRole('button', { name: 'Sign out' })
    expect(dialog.queryByRole('button', { name: 'Accept transfer' })).not.toBeInTheDocument()
  },
}

/** The API won't return the transfer, e.g. because the user is signed in to the wrong account. */
export const Inaccessible: Story = {
  parameters: { msw: { handlers: [ownershipTransferRetrieveNotFoundMock()] } },
  play: async () => {
    const dialog = await findDialog()
    await dialog.findByRole('button', { name: 'Sign out' })
  },
}

/** Accepting closes the modal, and the content stays put while it fades out. */
export const AcceptSucceeds: Story = {
  play: async ({ args }) => {
    const dialog = await findPendingDialog()
    await userEvent.click(dialog.getByRole('button', { name: 'Accept transfer' }))

    await waitFor(() => expect(args.onClose).toHaveBeenCalled())
    // The cache now holds the accepted transfer, but the content must stay put until the parent closes the modal.
    expect(dialog.getByRole('button', { name: 'Accept transfer' })).toBeInTheDocument()
  },
}

/** A server failure doesn't mean the transfer is gone, so the user can try again. */
export const AcceptServerError: Story = {
  parameters: { msw: { handlers: [ownershipTransferRetrieveMock(), ownershipTransferAcceptServerErrorMock()] } },
  play: async () => {
    const dialog = await findPendingDialog()
    await userEvent.click(dialog.getByRole('button', { name: 'Accept transfer' }))

    // The note that's always there, plus the error
    await waitFor(() => expect(dialog.getAllByRole('alert')).toHaveLength(2))
    expect(dialog.getByRole('button', { name: 'Accept transfer' })).toBeEnabled()
  },
}

/** When the sender asked for it, accepting moves on to the team's billing details instead of closing. */
export const AcceptWithBillingReview: Story = {
  beforeEach: seedEnvStore({ stripe_public_key: 'pk_test_mock' }),
  parameters: {
    msw: {
      handlers: [
        ownershipTransferRetrieveMock({ billing_review_requested: true }),
        ownershipTransferAcceptMock({ billing_review_requested: true }),
        stripeCustomerPortalMock(),
        stripePlanSubscriptionsMock(),
      ],
    },
  },
  play: async ({ args }) => {
    const dialog = await findPendingDialog()
    await userEvent.click(dialog.getByRole('button', { name: 'Accept transfer' }))

    await dialog.findByRole('button', { name: 'Update details' })
    expect(args.onClose).not.toHaveBeenCalled()
    await userEvent.click(dialog.getByRole('button', { name: 'Done' }))
    expect(args.onClose).toHaveBeenCalled()
  },
}
