import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse, delay } from 'msw'
import { expect, fn, screen, userEvent, waitFor } from 'storybook/test'
import type { PermissionAssignmentResponse } from '#/api/models/permissionAssignmentResponse'
import { onErrorDefaultHandler } from '#/api/onErrorDefaultHandler'
import {
  getAssetsPermissionAssignmentsCreateMockHandler,
  getAssetsPermissionAssignmentsDestroyMockHandler,
  getAssetsPermissionAssignmentsListMockHandler,
} from '#/api/react-query/manage-permissions/msw'
import {
  getAssetsRetrieveMockHandler,
  getAssetsRetrieveResponseMock,
} from '#/api/react-query/manage-projects-and-library-content/msw'
import ModalNew from '#/components/common/ModalNew'
import { meMockResponse } from '#/endpoints/me.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import ToasterConfig from '#/toasterConfig'
import { ANON_USERNAME_URL, buildUserUrl } from '#/users/utils'
import permConfig from './permConfig'
import { endpoints } from './permParser.mocks'
import SharingForm from './sharingForm.component'

const ASSET_UID = 'aSharingFormStory'
const OWNER_URL = buildUserUrl(meMockResponse.username)

const ownerPermission: PermissionAssignmentResponse = {
  url: `/api/v2/assets/${ASSET_UID}/permission-assignments/owner/`,
  user: OWNER_URL,
  permission: '/api/v2/permissions/manage_asset/',
  label: 'Manage project',
}

// Stateful, so a toggled permission comes back on the refetch that follows
let assignments: PermissionAssignmentResponse[] = []
// Per permission codename, so stories can make one save slower than another
let saveDelays: Record<string, number> = {}

const meta: Meta<typeof SharingForm> = {
  title: 'Features/SharingForm',
  component: SharingForm,
  tags: ['!autodocs'],
  decorators: [queryClientDecorator],
  args: { assetUid: ASSET_UID, rootUrl: 'https://kobo.kb' },
  beforeEach: () => {
    permConfig.setPermissions(endpoints.permissions.results)
    assignments = [ownerPermission]
    saveDelays = {}
  },
  parameters: {
    a11y: { disable: true },
    msw: {
      handlers: [
        getAssetsRetrieveMockHandler(() =>
          getAssetsRetrieveResponseMock({
            uid: ASSET_UID,
            name: 'Household survey',
            asset_type: 'survey',
            owner: OWNER_URL,
            owner__username: meMockResponse.username,
            owner_label: meMockResponse.username,
            permissions: assignments,
            assignable_permissions: [],
            project_ownership: null,
          }),
        ),
        getAssetsPermissionAssignmentsListMockHandler(() => assignments),
        // Delayed, so the switches' pending state can be seen
        getAssetsPermissionAssignmentsCreateMockHandler(async ({ request }) => {
          const body = (await request.json()) as { user: string; permission: string }
          const codename = body.permission.split('/').filter(Boolean).at(-1) ?? ''
          await delay(saveDelays[codename] ?? 300)
          const created = { ...body, url: `/api/v2/assets/${ASSET_UID}/permission-assignments/${codename}/`, label: '' }
          assignments = [...assignments, created]
          return created
        }),
        getAssetsPermissionAssignmentsDestroyMockHandler(async ({ params }) => {
          await delay(300)
          assignments = assignments.filter((perm) => !perm.url.endsWith(`/${params.uidPermissionAssignment}/`))
        }),
      ],
    },
  },
}

export default meta
type Story = StoryObj<typeof SharingForm>

const findPublicDataSwitch = () =>
  screen.findByRole('switch', { name: 'Anyone can view submissions made to this form' })

export const Default: Story = {}

export const ConfirmMakingDataPublic: Story = {
  play: async () => {
    const toggle = await findPublicDataSwitch()
    await userEvent.click(toggle)
    await userEvent.click(await screen.findByRole('button', { name: 'Make public' }))

    await expect(toggle).toBeChecked()
    await waitFor(() => expect(screen.queryByText('Make submission data public?')).not.toBeInTheDocument())
    // Also keeps the save from landing in the next story
    await waitFor(() => expect(toggle).toHaveAttribute('aria-busy', 'false'))
    await expect(toggle).toBeChecked()
  },
}

export const CancelMakingDataPublic: Story = {
  play: async () => {
    const toggle = await findPublicDataSwitch()
    await userEvent.click(toggle)
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }))

    await waitFor(() => expect(screen.queryByText('Make submission data public?')).not.toBeInTheDocument())
    await expect(toggle).not.toBeChecked()
  },
}

export const EscapeClosesOnlyConfirmation: Story = {
  args: { onRequestClose: fn() },
  // Same setup as `openSharingModal`, which is where nested Escape presses matter
  render: (args) => (
    <ModalNew
      opened
      onClose={() => args.onRequestClose?.()}
      closeOnEscape={false}
      title='Sharing Permissions'
      size='lg'
    >
      <SharingForm {...args} />
    </ModalNew>
  ),
  play: async ({ args }) => {
    await userEvent.click(await findPublicDataSwitch())
    await screen.findByText('Make submission data public?')
    await userEvent.keyboard('{Escape}')

    await waitFor(() => expect(screen.queryByText('Make submission data public?')).not.toBeInTheDocument())
    await expect(args.onRequestClose).not.toHaveBeenCalled()
  },
}

const findAnonymousSubmissionsSwitch = () =>
  screen.findByRole('switch', { name: 'Allow submissions to this form without a username and password' })

export const ToggleAnonymousSubmissions: Story = {
  play: async () => {
    const toggle = await findAnonymousSubmissionsSwitch()

    // Keyboard, to check the switch keeps focus while saving
    toggle.focus()
    await userEvent.keyboard(' ')
    await expect(toggle).toBeChecked()
    await expect(toggle).toHaveAttribute('aria-busy', 'true')
    await expect(toggle).toHaveFocus()
    await waitFor(() => expect(toggle).toHaveAttribute('aria-busy', 'false'))
    await expect(toggle).toBeChecked()

    await userEvent.keyboard(' ')
    await expect(toggle).not.toBeChecked()
    await waitFor(() => expect(toggle).toHaveAttribute('aria-busy', 'false'))
    await expect(toggle).not.toBeChecked()
    await expect(toggle).toHaveFocus()
  },
}

export const OneChangeAtATime: Story = {
  beforeEach: () => {
    assignments = [
      ownerPermission,
      {
        url: `/api/v2/assets/${ASSET_UID}/permission-assignments/view_asset/`,
        user: ANON_USERNAME_URL,
        permission: '/api/v2/permissions/view_asset/',
        label: '',
      },
    ]
    saveDelays = { view_submissions: 1500 }
  },
  play: async () => {
    const viewFormToggle = await screen.findByRole('switch', { name: 'Anyone can view this form' })
    const dataToggle = await findPublicDataSwitch()
    const anonymousToggle = await findAnonymousSubmissionsSwitch()

    await userEvent.click(dataToggle)
    await userEvent.click(await screen.findByRole('button', { name: 'Make public' }))

    // Removing `view_asset` would also remove the data being made public, so it has to wait
    await userEvent.click(viewFormToggle)
    await expect(viewFormToggle).toBeChecked()
    await expect(viewFormToggle).toHaveAttribute('aria-busy', 'true')
    // Also in the other hook instance
    await expect(anonymousToggle).toHaveAttribute('aria-busy', 'true')

    await waitFor(() => expect(dataToggle).toHaveAttribute('aria-busy', 'false'), { timeout: 3000 })
    await expect(dataToggle).toBeChecked()
    await expect(viewFormToggle).toBeChecked()
  },
}

let assetLoads = 0

export const RefreshFailsAfterSave: Story = {
  beforeEach: () => {
    assetLoads = 0
  },
  parameters: {
    msw: {
      handlers: [
        // The first load passes through to the default handler, the refresh after the save fails
        http.get('*/api/v2/assets/:uidAsset/', () => {
          assetLoads += 1
          return assetLoads > 1 ? HttpResponse.json({ detail: 'Nope' }, { status: 500 }) : undefined
        }),
        ...(meta.parameters?.msw.handlers ?? []),
      ],
    },
  },
  play: async () => {
    const toggle = await findAnonymousSubmissionsSwitch()

    await userEvent.click(toggle)
    await expect(toggle).toHaveAttribute('aria-busy', 'true')
    await waitFor(() => expect(toggle).toHaveAttribute('aria-busy', 'false'))
    // Nothing confirmed the save, so it shows the last known state
    await expect(toggle).not.toBeChecked()
  },
}

export const AnonymousSubmissionsSaveFails: Story = {
  // Mirrors the app: `queryClientDecorator` has no default `onError`, and only `app.jsx` mounts the toaster
  decorators: [
    (Story) => (
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { mutations: { onError: onErrorDefaultHandler } } })}
      >
        <Story />
        <ToasterConfig />
      </QueryClientProvider>
    ),
  ],
  parameters: {
    msw: {
      handlers: [
        http.post('*/api/v2/assets/:uidAsset/permission-assignments/', async () => {
          await delay(300)
          return HttpResponse.json({ detail: 'Nope' }, { status: 500 })
        }),
        ...(meta.parameters?.msw.handlers ?? []),
      ],
    },
  },
  play: async () => {
    const toggle = await findAnonymousSubmissionsSwitch()

    await userEvent.click(toggle)
    await expect(toggle).toHaveAttribute('aria-busy', 'true')
    await waitFor(() => expect(toggle).toHaveAttribute('aria-busy', 'false'))
    await expect(toggle).not.toBeChecked()
    // Shown by the default react-query error handler
    await screen.findByText('Nope')
  },
}
