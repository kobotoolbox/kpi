import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { RouterProvider, createMemoryRouter } from 'react-router-dom'
import { expect } from 'storybook/test'
import RouteErrorFallback from './RouteErrorFallback'

function Crash(): never {
  const error = new Error('Something broke while rendering')
  // A real stack carries the build's host and hashed chunk URLs, so Chromatic would see a change on every build
  error.stack = [
    'Error: Something broke while rendering',
    '    at Crash (js-router-RouteErrorFallback-stories.iframe.bundle.js:26:9)',
    '    at renderWithHooks (vendors.iframe.bundle.js:122942:18)',
    '    at beginWork (vendors.iframe.bundle.js:129078:16)',
  ].join('\n')
  throw error
}

/** A real data router, so the story goes through the same `errorElement` path as the app */
function CrashingApp() {
  const router = createMemoryRouter([{ path: '/', element: <Crash />, errorElement: <RouteErrorFallback /> }])
  return <RouterProvider router={router} />
}

/** What users see when a route throws during render */
const meta: Meta<typeof CrashingApp> = {
  title: 'Features/RouteErrorFallback',
  component: CrashingApp,
}

export default meta
type Story = StoryObj<typeof CrashingApp>

export const Default: Story = {
  play: async ({ canvas }) => {
    await expect(await canvas.findByText('Something broke while rendering')).toBeInTheDocument()
    await expect(canvas.getByText(/Crash/)).toBeInTheDocument()
    await expect(canvas.queryByText(/Hey developer/)).not.toBeInTheDocument()
  },
}
