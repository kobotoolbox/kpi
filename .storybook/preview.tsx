import '@mantine/core/styles.css'
// ‼️ import notifications styles after core package styles
import '@mantine/notifications/styles.css';
import '@mantine/dropzone/styles.css'
import '../jsapp/js/fonts'
import '../jsapp/scss/main.scss'
// Focus ring styles need to go after main styles
import '../jsapp/js/theme/kobo/focusRing.css'
import '#/bemComponents'
import { FeatureFlag } from '../jsapp/js/featureFlags'
import { MantineProvider, useMantineColorScheme } from '@mantine/core'
import { Notifications } from '@mantine/notifications';
import { DARK_MODE_EVENT_NAME } from '@storybook-community/storybook-dark-mode'
import type { Preview } from '@storybook/react'
import * as mswAddon from 'msw-storybook-addon'
import { useEffect } from 'react'
import { addons } from 'storybook/preview-api'
import environmentMock from '#/endpoints/environment.mocks'
import meMock from '#/endpoints/me.mocks'
import { hydrateProfileStoreForStories } from '#/stores/profile.mocks'
import { cssVariablesResolverKobo, themeKobo } from '../jsapp/js/theme'

// Imported with `as` to avoid having confusing `initialize` (i.e. what does it initialize?)
const worker = mswAddon.initialize({}, [meMock, environmentMock])

const channel = addons.getChannel()

// To make it possible for the code to know if running in the context of Storybook
window.isStorybook = true

// Patch sessionStorage for Storybook to always enable all feature flags
const allFlags = Object.values(FeatureFlag).reduce((acc, flag) => {
  acc[flag] = true
  return acc
}, {} as Record<string, boolean>)
window.sessionStorage.setItem('feature_flags', JSON.stringify(allFlags))

function ColorSchemeWrapper({ children }: { children: JSX.Element }) {
  const { setColorScheme } = useMantineColorScheme()
  const handleColorScheme = (value: string) => setColorScheme(value ? 'dark' : 'light')

  useEffect(() => {
    channel.on(DARK_MODE_EVENT_NAME, handleColorScheme)
    return () => channel.off(DARK_MODE_EVENT_NAME, handleColorScheme)
  }, [channel])

  return <>{children}</>
}

const preview: Preview = {
  decorators: [
    (Story) => <ColorSchemeWrapper>{Story()}</ColorSchemeWrapper>,
    (Story) => (
      <MantineProvider theme={themeKobo} cssVariablesResolver={cssVariablesResolverKobo}>
        <Notifications />
        {Story()}
      </MantineProvider>
    ),
  ],
  loaders: [mswAddon.mswLoader],
  // Waits for MSW before any story file loads, since stores like `envStore` fetch on import.
  beforeAll: async () => {
    await mswAddon.mswLoader({ parameters: {} })
  },
  // `profileStore` is a singleton that kicks off its `/me/` request on import,
  // which can lose the race against the MSW worker starting up. Re-apply a
  // settled logged-in state before each story so components gated on the session
  // never get stuck on a loading spinner. See `profile.mocks.ts` for details.
  beforeEach: () => {
    hydrateProfileStoreForStories()
  },
  tags: ['autodocs'],
  parameters: {
    actions: { argTypesRegex: '^on[A-Z].*' },
    controls: {
      matchers: {
        color: /(background|color)$/i,
        date: /Date$/,
      },
    },
    // Default: fail on a11y violations
    // Stories can opt-out with a11y: { disable: true }
    a11y: { test: 'error' },
    verbose: false,
  },
}

export default preview
