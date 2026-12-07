import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { http, HttpResponse } from 'msw'
import { getWorker } from 'msw-storybook-addon'
import { toast } from 'react-hot-toast'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import { getOrganizationsOwnershipTransfersCancelPartialUpdateMockHandler } from '#/api/react-query/user-team-organization-usage/msw'
import { TOO_SHORT_SEARCH_WARNING } from '#/components/common/searchPhrase.constants'
import organizationMock from '#/endpoints/organization.mocks'
import organizationMembersMock, { buildMember } from '#/endpoints/organizationMembers.mocks'
import { ownershipTransferMock } from '#/endpoints/organizationOwnershipTransfers.mocks'
import { FeatureFlag } from '#/featureFlags'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import { RequireOrg } from '#/router/RequireOrg'
import ToasterConfig from '#/toasterConfig'
import MembersRoute from './MembersRoute'

/**
 * Nothing on this route asks for in-app messages, but `helpBubbleStore` does on load, and unmocked it 404s against the
 * dev server and raises a red "Not Found" toast. Harmless anywhere else, misleading here: these stories mount a toaster
 * (see below) and one of them is *about* a toast.
 */
const helpBubbleMock = http.get('*/help/in_app_messages{/}?', () =>
  HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
)

/**
 * Returns the cell of `username`'s row that sits under the `columnLabel` header. Both security columns render an
 * icon-only badge, so there is no text to search for - the column has to be found by position.
 */
function cellUnderColumn(canvas: ReturnType<typeof within>, username: string, columnLabel: string) {
  const columnIndex = canvas
    .getAllByRole('columnheader')
    .findIndex((header: HTMLElement) => header.textContent?.trim() === columnLabel)
  expect(columnIndex).toBeGreaterThan(-1)

  const row = canvas.getByText(username).closest('tr')
  return row!.children[columnIndex]
}

/** Types into the search box and waits for the debounce to commit. */
async function search(canvas: ReturnType<typeof within>, phrase: string) {
  const input = await canvas.findByRole('textbox', { name: /search members/i })
  await userEvent.clear(input)
  await userEvent.type(input, phrase)
  // The input debounces before it tells the route, so nothing is requested on the first keystroke.
  await waitFor(() => expect(input).toHaveValue(phrase))
  return input
}

const meta: Meta<typeof MembersRoute> = {
  title: 'Features/MembersRoute',
  component: MembersRoute,
  tags: ['!autodocs'],
  parameters: {
    msw: { handlers: [organizationMock(), organizationMembersMock(), helpBubbleMock] },
    a11y: { disable: true },
  },
  // `react-hot-toast` keeps its queue in module state, so a toast raised by one story would otherwise still be on
  // screen in the next one - which matters here, because some of these stories assert that *no* toast shows up.
  beforeEach: () => {
    toast.remove()
  },
  decorators: [
    (Story) => (
      <RequireOrg>
        {/* The real app mounts this in `app.jsx`; without it `notify()` output has nowhere to render. */}
        <ToasterConfig />
        <Story />
      </RequireOrg>
    ),
    queryClientDecorator,
  ],
}

export default meta
type Story = StoryObj<typeof MembersRoute>

/**
 * No search yet: every member is listed and the search box sits next to the page title. The rows ("alice", "alvin",
 * "bob") come from `membersMockList` in the endpoint mock.
 */
export const Default: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await canvas.findByText('alice')
    expect(canvas.getByText('bob')).toBeInTheDocument()
    expect(canvas.getByRole('textbox', { name: /search members/i })).toHaveAttribute('placeholder', 'Search members')
  },
}

/**
 * The SSO column belongs to every team, including one on a server with no SSO provider configured - which is the case
 * here, as the global `/environment` mock ships an empty `social_apps`. Members who have connected an SSO account get
 * the active badge anyway, everyone else reads as inactive.
 */
export const SsoColumnWithoutSsoProvider: Story = {
  parameters: {
    msw: {
      handlers: [
        organizationMock(),
        organizationMembersMock([
          buildMember('alice', 'Alice Alvarez', { user__has_sso_enabled: true }),
          buildMember('bob', 'Bob Brown', { user__has_sso_enabled: false }),
        ]),
        helpBubbleMock,
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('alice')

    expect(cellUnderColumn(canvas, 'alice', 'SSO').querySelector('.k-icon-check')).toBeInTheDocument()
    expect(cellUnderColumn(canvas, 'bob', 'SSO').querySelector('.k-icon-minus')).toBeInTheDocument()
  },
}

/** A usable phrase reaches the endpoint and the table shows only the matches. */
export const SearchNarrowsList: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('bob')

    await search(canvas, 'alice')

    await waitFor(() => expect(canvas.queryByText('bob')).not.toBeInTheDocument())
    expect(canvas.getByText('alice')).toBeInTheDocument()
    expect(canvas.queryByText('alvin')).not.toBeInTheDocument()
  },
}

export const SearchPhraseTooShort: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('alice')

    await search(canvas, 'al')

    // Nothing was filtered out, and crucially neither an error nor a nag surfaced.
    expect(canvas.getByText('bob')).toBeInTheDocument()
    expect(canvas.getByText('alice')).toBeInTheDocument()
    expect(canvas.queryByText(TOO_SHORT_SEARCH_WARNING)).not.toBeInTheDocument()
  },
}

/** Pressing Enter means "search this now", so that is when a too-short phrase gets explained - as a toast. */
export const SearchPhraseTooShortWarnsOnEnter: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('alice')

    const input = await search(canvas, 'al')
    await userEvent.type(input, '{enter}')

    await canvas.findByText(TOO_SHORT_SEARCH_WARNING)
    // The list is still all of them - the warning explains the lack of filtering, it isn't an error.
    expect(canvas.getByText('bob')).toBeInTheDocument()
  },
}

/** One more character makes for a real search. */
export const SearchPhraseGrowsIntoRealSearch: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('alice')

    await search(canvas, 'al')
    expect(canvas.getByText('bob')).toBeInTheDocument()

    await search(canvas, 'alv')

    await waitFor(() => expect(canvas.queryByText('bob')).not.toBeInTheDocument())
    expect(canvas.getByText('alvin')).toBeInTheDocument()
  },
}

/** An empty result set is a legitimate answer, so it gets a message rather than a bare table header. */
export const SearchWithoutMatches: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('alice')

    await search(canvas, 'nobody')

    await canvas.findByText('No members match "nobody"')
    expect(canvas.queryByText('alice')).not.toBeInTheDocument()
  },
}

/**
 * A phrase the backend query parser refuses (an apostrophe opens an unterminated string literal) must not leave the
 * user staring at an empty page - and the search box has to stay put so they can fix the phrase.
 *
 * In the real app the failed query also raises an error toast carrying the backend's own wording, from the query
 * client's default `throwOnError`. Storybook's mock query client doesn't wire that up, hence only the inline alert here.
 */
export const SearchRejectedByBackend: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('alice')

    await search(canvas, "o'brien")

    await canvas.findByText(/could not search the members list/i)
    expect(canvas.getByRole('textbox', { name: /search members/i })).toBeInTheDocument()
  },
}

/** The team's members, one of them an admin with an ownership transfer in `status`, the other another admin */
const transferMembersMocks = (status: OrganizationOwnershipTransferStatusEnum | null) => [
  organizationMock({ is_mmo: true, has_pending_ownership_transfer: status !== null }),
  organizationMembersMock([
    buildMember('matt90', 'Matthew Sungur', {
      role: MemberRoleEnum.admin,
      pending_transfer: status ? ownershipTransferMock({ recipient: 'matt90', status }) : null,
    }),
    buildMember('alvin', 'Alvin Ailey', { role: MemberRoleEnum.admin }),
  ]),
  helpBubbleMock,
]

/** Turns `transferTeamOwnershipEnabled` on for a story, as starting a transfer is behind it */
const enableTransferFlag = () => {
  sessionStorage.setItem('feature_flags', JSON.stringify({ [FeatureFlag.transferTeamOwnershipEnabled]: true }))
  return () => sessionStorage.removeItem('feature_flags')
}

/** Opens the actions menu on `fullName`'s row, and returns the page, which the menu renders into */
async function openRowMenu(canvasElement: HTMLElement, fullName: string) {
  const canvas = within(canvasElement)
  await canvas.findByText(fullName)
  const row = canvas.getByText(fullName).closest('tr')!
  await userEvent.click(within(row).getByRole('button'))
  return { row, page: within(canvasElement.ownerDocument.body) }
}

/**
 * A member with a pending ownership transfer (always an admin, as the backend
 * requires) shows a different badge, a disabled role selector, and
 * "Resend request" / "Cancel request" in the actions menu.
 */
export const PendingOwnerTransfer: Story = {
  parameters: { msw: { handlers: transferMembersMocks(OrganizationOwnershipTransferStatusEnum.pending) } },
  play: async ({ canvasElement }) => {
    const { row, page } = await openRowMenu(canvasElement, 'Matthew Sungur')

    // Badge shows "Pending owner" instead of "Active"
    expect(within(row).getByText('Pending owner')).toBeInTheDocument()

    // Role selector is disabled
    expect(within(row).getByDisplayValue('Admin')).toBeDisabled()

    // Actions menu shows transfer-specific items
    await page.findByRole('menuitem', { name: 'Resend request' })
    expect(page.getByRole('menuitem', { name: 'Cancel request' })).toBeEnabled()
  },
}

/** Once accepted, a transfer can't be resent or cancelled anymore, so the menu only says why. */
export const AcceptedOwnerTransfer: Story = {
  parameters: { msw: { handlers: transferMembersMocks(OrganizationOwnershipTransferStatusEnum.accepted) } },
  play: async ({ canvasElement }) => {
    const { page } = await openRowMenu(canvasElement, 'Matthew Sungur')

    const cancelItem = await page.findByRole('menuitem', { name: 'Cancel request' })
    expect(cancelItem).toHaveAttribute('aria-disabled', 'true')
    expect(page.queryByRole('menuitem', { name: 'Resend request' })).not.toBeInTheDocument()
  },
}

/** While one admin has a transfer going, no other admin can be made owner. */
export const OtherAdminDuringTransfer: Story = {
  parameters: { msw: { handlers: transferMembersMocks(OrganizationOwnershipTransferStatusEnum.pending) } },
  beforeEach: enableTransferFlag,
  play: async ({ canvasElement }) => {
    const { page } = await openRowMenu(canvasElement, 'Alvin Ailey')

    const makeOwnerItem = await page.findByRole('menuitem', { name: 'Make owner' })
    expect(makeOwnerItem).toHaveAttribute('aria-disabled', 'true')
  },
}

/**
 * Cancelling updates the table without a reload: the row loses its transfer, and the other admin can be made owner
 * again. The organization is cached for the whole page load, so the latter only happens if cancelling refreshes it.
 */
export const CancelOwnerTransfer: Story = {
  parameters: {
    msw: {
      handlers: [
        ...transferMembersMocks(OrganizationOwnershipTransferStatusEnum.pending),
        getOrganizationsOwnershipTransfersCancelPartialUpdateMockHandler(() => {
          // From now on the backend answers as it would after cancelling. The addon resets runtime handlers between
          // stories, so this stays inside this one.
          getWorker().use(...transferMembersMocks(null))
          return ownershipTransferMock({
            recipient: 'matt90',
            status: OrganizationOwnershipTransferStatusEnum.cancelled,
          })
        }),
      ],
    },
  },
  beforeEach: enableTransferFlag,
  play: async ({ canvasElement }) => {
    const { page: menuPage } = await openRowMenu(canvasElement, 'Matthew Sungur')
    await userEvent.click(await menuPage.findByRole('menuitem', { name: 'Cancel request' }))

    // Looked up afresh each time, as the refetched row may be a new element
    const canvas = within(canvasElement)
    await waitFor(() => {
      const row = canvas.getByText('Matthew Sungur').closest('tr')!
      expect(within(row).getByText('Active')).toBeInTheDocument()
    })

    // The organization refreshes in its own request, which can land after the members did. When it does, the table
    // rebuilds its cells, closing any open menu - so reopen it until "Make owner" shows as available.
    const page = within(canvasElement.ownerDocument.body)
    await waitFor(async () => {
      if (!page.queryByRole('menu')) {
        const row = canvas.getByText('Alvin Ailey').closest('tr')!
        await userEvent.click(within(row).getByRole('button'))
      }
      expect(page.getByRole('menuitem', { name: 'Make owner' })).not.toHaveAttribute('aria-disabled')
    })
  },
}

/** The error is not a dead end: fixing the phrase brings the table back. */
export const SearchRecoversFromRejectedPhrase: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('alice')

    await search(canvas, "o'brien")
    await canvas.findByText(/could not search the members list/i)

    await search(canvas, 'bob')

    await canvas.findByText('bob')
    expect(canvas.queryByText(/could not search the members list/i)).not.toBeInTheDocument()
  },
}
