import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { http, HttpResponse, delay } from 'msw'
import { expect, fn, screen, userEvent, waitFor } from 'storybook/test'
import type { PermissionAssignmentResponse } from '#/api/models/permissionAssignmentResponse'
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
import { buildUserUrl } from '#/users/utils'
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

const meta: Meta<typeof SharingForm> = {
  title: 'Features/SharingForm',
  component: SharingForm,
  tags: ['!autodocs'],
  decorators: [queryClientDecorator],
  args: { assetUid: ASSET_UID },
  beforeEach: () => {
    permConfig.setPermissions(endpoints.permissions.results)
    assignments = [ownerPermission]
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
          await delay(300)
          const body = (await request.json()) as { user: string; permission: string }
          const codename = body.permission.split('/').filter(Boolean).at(-1)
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

    await waitFor(() => expect(toggle).toBeChecked())
    await waitFor(() => expect(screen.queryByText('Make submission data public?')).not.toBeInTheDocument())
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

export const ToggleAnonymousSubmissions: Story = {
  play: async () => {
    const toggle = await screen.findByRole('switch', {
      name: 'Allow submissions to this form without a username and password',
    })

    await userEvent.click(toggle)
    await expect(toggle).toBeDisabled()
    await waitFor(() => expect(toggle).toBeChecked())
    await expect(toggle).toBeEnabled()
  },
}

export const AnonymousSubmissionsSaveFails: Story = {
  // Only `app.jsx` mounts the toaster, so the error notification needs its own here
  decorators: [
    (Story) => (
      <>
        <Story />
        <ToasterConfig />
      </>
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
    const toggle = await screen.findByRole('switch', {
      name: 'Allow submissions to this form without a username and password',
    })

    await userEvent.click(toggle)
    await expect(toggle).toBeDisabled()
    await waitFor(() => expect(toggle).toBeEnabled())
    await expect(toggle).not.toBeChecked()
    // Sent by the reflux bridge's `assignAssetPermission.failed`
    await screen.findByText('Failed to update permissions')
  },
}
