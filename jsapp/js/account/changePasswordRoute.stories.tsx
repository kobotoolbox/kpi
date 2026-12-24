import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { Outlet } from 'react-router-dom'
import { reactRouterOutlets, reactRouterParameters, withRouter } from 'storybook-addon-remix-react-router'
import { userEvent, within } from 'storybook/test'
import { mfaAuthenticatorsMock } from '#/endpoints/mfa.mocks'
import { seedEnvStore } from '#/envStore.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import ChangePasswordRoute from './changePasswordRoute.component'
import { ACCOUNT_ROUTES } from './routes.constants'

/** The addon renders the story at the parent route, so this is what the matched route lands in. */
const RouteHost = () => <Outlet />

const meta: Meta<typeof RouteHost> = {
  title: 'Features/ChangePasswordRoute',
  component: RouteHost,
  tags: ['!autodocs'],
  parameters: {
    layout: 'fullscreen',
    msw: { handlers: [mfaAuthenticatorsMock({ totp: null })] },
    reactRouter: reactRouterParameters({
      location: { path: ACCOUNT_ROUTES.CHANGE_PASSWORD },
      routing: reactRouterOutlets({ path: '/' }, [
        { path: ACCOUNT_ROUTES.CHANGE_PASSWORD, element: <ChangePasswordRoute /> },
        { path: ACCOUNT_ROUTES.SECURITY, element: <h1>Security</h1> },
      ]),
    }),
  },
  beforeEach: seedEnvStore({}),
  decorators: [withRouter, queryClientDecorator],
}

export default meta
type Story = StoryObj<typeof RouteHost>

/** Closing goes to Security, even with no history to go back to */
export const CloseGoesToSecurity: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await canvas.findByLabelText('Current Password')
    // The close button has no name, but it comes first
    await userEvent.click(canvas.getAllByRole('button')[0])

    await canvas.findByRole('heading', { level: 1, name: 'Security' })
  },
}
