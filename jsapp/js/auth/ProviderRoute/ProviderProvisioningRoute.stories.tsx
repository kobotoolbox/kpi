import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { reactRouterOutlet, reactRouterParameters, withRouter } from 'storybook-addon-remix-react-router'
import { expect, fn, waitFor, within } from 'storybook/test'
import type { SocialAccountProvisioningResponse } from '#/api/models/socialAccountProvisioningResponse'
import {
  getSocialAccountsProvisioningCreateMockHandler,
  getSocialAccountsProvisioningCreateResponseMock,
} from '#/api/react-query/authentication/msw'
import AuthContainer from '#/auth/AuthContainer/AuthContainer'
import { sessionAnonymousMock } from '#/endpoints/allauth.mocks'
import { makeEnvironmentMock } from '#/endpoints/environment.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import { AUTH_ROUTES, ROUTES } from '#/router/routerConstants'
import { setAnonymousProfileForStories } from '#/stores/profile.mocks'
import ProviderProvisioningRoute from './ProviderProvisioningRoute'

/** Every poll gets the same answer, which is all a story needs to land in one state. */
const storyHandlers = (provisioning: Partial<SocialAccountProvisioningResponse>) => [
  makeEnvironmentMock(),
  sessionAnonymousMock(),
  getSocialAccountsProvisioningCreateMockHandler(getSocialAccountsProvisioningCreateResponseMock(provisioning)),
]

/** Stands in for the page load a finished login ends with, so no story navigates Storybook away. */
const onAuthenticated = fn()

const Subject = () => <ProviderProvisioningRoute onAuthenticated={onAuthenticated} />

const meta: Meta<typeof AuthContainer> = {
  title: 'Features/ProviderProvisioningRoute',
  component: AuthContainer,
  // Docs view can't render a full page frame usefully
  tags: ['!autodocs'],
  parameters: {
    layout: 'fullscreen',
    msw: { handlers: storyHandlers({ ready: false, expired: false }) },
    reactRouter: reactRouterParameters({
      location: { path: AUTH_ROUTES.PROVIDER_PROVISIONING },
      routing: reactRouterOutlet({ path: ROUTES.AUTH_ROOT }, { path: 'provider/provisioning', element: <Subject /> }),
    }),
  },
  // Nobody is logged in until the account arrives. Returning the teardown is not optional.
  beforeEach: () => {
    onAuthenticated.mockClear()
    return setAnonymousProfileForStories()
  },
  decorators: [withRouter, queryClientDecorator],
}

export default meta
type Story = StoryObj<typeof AuthContainer>

/** The account has not arrived yet. */
export const Waiting: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await canvas.findByText('Please wait while your account is being set up. This will only take a moment.')
    expect(onAuthenticated).not.toHaveBeenCalled()
  },
}

/** The account arrived and the server finished the login, so the card holds still while the app loads. */
export const SignedIn: Story = {
  parameters: {
    msw: {
      handlers: storyHandlers({
        ready: true,
        expired: false,
        redirect_url: '/#/projects/home',
        verification_email: null,
      }),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await waitFor(() => expect(onAuthenticated).toHaveBeenCalledWith('/#/projects/home'))
    expect(canvas.getByRole('heading', { level: 1, name: 'Provisioning your account…' })).toBeInTheDocument()
  },
}

/** The account arrived, but this server wants the address confirmed before the login goes through. */
export const CheckInbox: Story = {
  parameters: {
    msw: {
      handlers: storyHandlers({
        ready: true,
        expired: false,
        redirect_url: '/accounts/confirm-email/',
        verification_email: 'sallyride@nasa.com',
      }),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await canvas.findByRole('heading', { level: 1, name: 'Confirm your email address' })
    await canvas.findByText('sallyride@nasa.com')
    expect(onAuthenticated).not.toHaveBeenCalled()
  },
}

/** The identity provider never sent the account, so the server gave up. */
export const TimedOut: Story = {
  parameters: { msw: { handlers: storyHandlers({ ready: false, expired: true }) } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await canvas.findByText('Sorry, provisioning data were not received for your account. Please try again later.')
    expect(canvas.getByRole('link', { name: 'Back to login' })).toHaveAttribute('href', AUTH_ROUTES.LOGIN)
  },
}
