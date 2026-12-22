import { MantineProvider } from '@mantine/core'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { AssetResponse } from '#/dataInterface'
import { themeKobo } from '#/theme'
import { sendInvite } from './transferProjects.api'
import TransferProjects from './transferProjects.component'

jest.mock('./transferProjects.api', () => {
  return {
    ...jest.requireActual('./transferProjects.api'),
    sendInvite: jest.fn(),
    cancelInvite: jest.fn(),
  }
})

jest.mock('#/account/usage/useOrganizationsServiceUsageSummary', () => {
  return {
    useOrganizationsServiceUsageSummary: () => {
      return { data: undefined }
    },
  }
})

jest.mock('#/envStore', () => {
  return { __esModule: true, default: { data: { usage_limit_enforcement: false } } }
})

jest.mock('#/stores/profile', () => {
  return {
    __esModule: true,
    default: { currentAccount: { username: 'owner' } },
  }
})

jest.mock('#/supportUrls', () => {
  return { getSupportUrl: () => undefined }
})

const ASSET = { uid: 'a1', name: 'My project', owner__username: 'owner', project_ownership: null } as AssetResponse

async function openModalAndSubmit(username: string) {
  const user = userEvent.setup()
  render(
    <MantineProvider theme={themeKobo}>
      <TransferProjects asset={ASSET} />
    </MantineProvider>,
  )
  await user.click(screen.getByRole('button', { name: 'Transfer' }))
  await user.type(screen.getByPlaceholderText('Enter username here'), username)
  await user.click(screen.getByRole('button', { name: 'Transfer project' }))
  return user
}

describe('TransferProjects', () => {
  beforeEach(() => {
    jest.clearAllMocks()
  })

  it('shows a "user not found" error and stops the pending state when the API responds with 400', async () => {
    ;(sendInvite as jest.Mock).mockRejectedValue({ status: 400 })

    await openModalAndSubmit('nobody')

    await screen.findByText('User not found. Please try again.')
    chai.expect((sendInvite as jest.Mock).mock.calls).to.deep.equal([['nobody', 'a1']])
    await waitFor(() =>
      chai.expect(screen.getByRole('button', { name: 'Transfer project' }).hasAttribute('disabled')).to.equal(false),
    )
  })

  it('does not show the "user not found" error for other failures', async () => {
    ;(sendInvite as jest.Mock).mockRejectedValue({ status: 500 })

    await openModalAndSubmit('someone')

    await waitFor(() => chai.expect((sendInvite as jest.Mock).mock.calls.length).to.equal(1))
    chai.expect(screen.queryByText('User not found. Please try again.')).to.equal(null)
  })
})
