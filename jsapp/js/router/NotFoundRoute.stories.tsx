import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { Link, RouterProvider, createHashRouter } from 'react-router-dom'
import { expect, userEvent, within } from 'storybook/test'
import { AuthThemeEnum } from '#/api/models/authThemeEnum'
import { setLoginBackgroundMetaForStories } from '#/auth/AuthContainer/authContainer.mocks'
import backgroundImageUrl from '#/auth/AuthContainer/salah-darwish-story-bg.webp'
import { narrowViewportDecorator } from '#/auth/authStoryHelpers'
import { sessionAnonymousMock, sessionAuthenticatedMock, sessionNeverAnswersMock } from '#/endpoints/allauth.mocks'
import { makeAuthConfigurationMock } from '#/endpoints/environment.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import { AUTH_ROUTES, PROJECTS_ROUTES, ROUTES } from '#/router/routerConstants'
import NotFoundRoute from './NotFoundRoute'

const MISSING_PATH = '/forms/aStoryAsset/no-such-tab'

const NOT_FOUND_HEADING = { level: 1, name: 'Page not found (404)' }

/** Somewhere to come from, with a broken link on it. */
const PreviousPageStub = () => (
  <>
    <h1>My library</h1>
    {/* Inherits the text colour, as the theme's link blue fails axe's contrast check on white */}
    <Link to={MISSING_PATH} style={{ color: 'inherit' }}>
      Broken link
    </Link>
  </>
)

/** The router's catch-all, plus stubs for every place the button can lead to. */
const createStoryRouter = () =>
  createHashRouter([
    { path: ROUTES.MY_LIBRARY, element: <PreviousPageStub /> },
    { path: PROJECTS_ROUTES.MY_PROJECTS, element: <h1>Project list</h1> },
    { path: AUTH_ROUTES.LOGIN, element: <h1>Login screen</h1> },
    { path: '*', element: <NotFoundRoute /> },
  ])

/** Made in `beforeEach`, once the address is set */
let storyRouter: ReturnType<typeof createStoryRouter> | undefined

const RouteHost = () => (storyRouter ? <RouterProvider router={storyRouter} /> : null)

const meta: Meta<typeof RouteHost> = {
  title: 'Features/NotFoundRoute',
  component: RouteHost,
  // Docs view can't render a full page frame usefully
  tags: ['!autodocs'],
  parameters: {
    layout: 'fullscreen',
    msw: { handlers: [sessionAuthenticatedMock()] },
    startPath: MISSING_PATH,
  },
  // A real hash router, not the addon's memory one, as "Go back" reads the browser history it writes
  beforeEach: ({ parameters }) => {
    // No state, so the router starts this entry as the first page of a visit
    window.history.replaceState(null, '', `#${parameters.startPath}`)
    storyRouter = createStoryRouter()

    return () => {
      storyRouter?.dispose()
      storyRouter = undefined
      window.history.replaceState(null, '', window.location.pathname + window.location.search)
    }
  },
  decorators: [queryClientDecorator],
}

export default meta
type Story = StoryObj<typeof RouteHost>

/** Signed in: the way out is back to the app */
export const SignedIn: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await canvas.findByRole('button', { name: 'Go back' })
    expect(canvas.getByRole('heading', NOT_FOUND_HEADING)).toBeInTheDocument()
    expect(canvas.queryByRole('link', { name: 'Log in' })).not.toBeInTheDocument()
  },
}

/** Signed out: the way out is the login screen, with no `next`, as there's nothing here to come back to */
export const SignedOut: Story = {
  parameters: { msw: { handlers: [sessionAnonymousMock()] } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    const loginLink = await canvas.findByRole('link', { name: 'Log in' })
    expect(loginLink).toHaveAttribute('href', `#${AUTH_ROUTES.LOGIN}`)
    expect(canvas.queryByRole('button', { name: 'Go back' })).not.toBeInTheDocument()
  },
}

/** Until the session check answers, it's unclear which button to offer */
export const CheckingSession: Story = {
  parameters: { msw: { handlers: [sessionNeverAnswersMock()] } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    expect(await canvas.findByRole('button', { name: 'Loading…' })).toBeDisabled()
  },
}

/** Landed straight on the missing page, so "Go back" has nothing to go back to and opens the project list */
export const GoBackWithoutHistory: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await userEvent.click(await canvas.findByRole('button', { name: 'Go back' }))
    await canvas.findByRole('heading', { level: 1, name: 'Project list' })
  },
}

/** Followed a broken link, so "Go back" returns to the page it was on */
export const GoBackToPreviousPage: Story = {
  parameters: { startPath: ROUTES.MY_LIBRARY },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await userEvent.click(await canvas.findByRole('link', { name: 'Broken link' }))
    await userEvent.click(await canvas.findByRole('button', { name: 'Go back' }))
    await canvas.findByRole('heading', { level: 1, name: 'My library' })
  },
}

/** Edited the address by hand, which gives the entry no router state, but "Go back" still returns to the page before */
export const GoBackFromTypedAddress: Story = {
  parameters: { startPath: ROUTES.MY_LIBRARY },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await canvas.findByRole('heading', { level: 1, name: 'My library' })
    // What typing in the address bar does
    window.location.hash = MISSING_PATH
    await userEvent.click(await canvas.findByRole('button', { name: 'Go back' }))
    await canvas.findByRole('heading', { level: 1, name: 'My library' })
  },
}

/** The server's custom theme: background photo, white logo and footer */
export const CustomTheme: Story = {
  parameters: {
    msw: {
      handlers: [
        sessionAuthenticatedMock(),
        makeAuthConfigurationMock(
          { theme: AuthThemeEnum.custom, background_image_url: backgroundImageUrl },
          { terms_of_service_url: 'https://example.org/terms', privacy_policy_url: 'https://example.org/privacy' },
        ),
      ],
    },
  },
  // Mimics what the Django template does
  beforeEach: setLoginBackgroundMetaForStories(backgroundImageUrl),
  // The footer links come from `/environment` too, so having one means the theme has landed
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await canvas.findByRole('link', { name: 'Terms of Service' })
    await canvas.findByRole('button', { name: 'Go back' })
  },
}

/** Phone width: the card gives up some of its padding */
export const PhoneWidth: Story = {
  decorators: [narrowViewportDecorator],
  play: SignedIn.play,
}
