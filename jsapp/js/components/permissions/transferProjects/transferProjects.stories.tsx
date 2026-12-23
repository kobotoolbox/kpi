import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { http, HttpResponse } from 'msw'
import { expect, screen, userEvent, waitFor } from 'storybook/test'
import { getAssetsRetrieveResponseMock } from '#/api/react-query/manage-projects-and-library-content/msw'
import type { AssetResponse } from '#/dataInterface'
import { meMockResponse } from '#/endpoints/me.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import TransferProjects from './transferProjects.component'

const INVITES_URL = '*/api/v2/project-ownership/invites/'
const USER_NOT_FOUND = 'User not found. Please try again.'

const asset = {
  ...getAssetsRetrieveResponseMock({
    uid: 'aTransferProjects',
    name: 'Household survey',
    owner__username: meMockResponse.username,
    project_ownership: null,
  }),
} as unknown as AssetResponse

const meta: Meta<typeof TransferProjects> = {
  title: 'Features/TransferProjects',
  component: TransferProjects,
  tags: ['!autodocs'],
  decorators: [queryClientDecorator],
  args: { asset },
  parameters: { a11y: { disable: true } },
}

export default meta
type Story = StoryObj<typeof TransferProjects>

async function submitTransfer(username: string) {
  await userEvent.click(await screen.findByRole('button', { name: 'Transfer' }))
  await userEvent.type(await screen.findByPlaceholderText('Enter username here'), username)
  await userEvent.click(await screen.findByRole('button', { name: 'Transfer project' }))
}

export const Default: Story = {}

/** The API answers 400 when the recipient does not exist */
export const UserNotFound: Story = {
  parameters: {
    msw: { handlers: [http.post(INVITES_URL, () => HttpResponse.json({}, { status: 400 }))] },
  },
  play: async () => {
    await submitTransfer('nobody')

    await screen.findByText(USER_NOT_FOUND)
    // The pending state must end so the user can retry
    await waitFor(() => expect(screen.getByRole('button', { name: 'Transfer project' })).toBeEnabled())
  },
}

export const OtherFailureShowsNoUserError: Story = {
  parameters: {
    msw: { handlers: [http.post(INVITES_URL, () => HttpResponse.json({}, { status: 500 }))] },
  },
  play: async () => {
    await submitTransfer('someone')

    await waitFor(() => expect(screen.getByRole('button', { name: 'Transfer project' })).toBeEnabled())
    await expect(screen.queryByText(USER_NOT_FOUND)).not.toBeInTheDocument()
  },
}
