import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, waitFor, within } from 'storybook/test'
import { UsageLimitTypes } from '#/account/stripe.types'
import languageDetailMock from '#/endpoints/languageDetail.mocks'
import languagesMock from '#/endpoints/languages.mocks'
import organizationServiceUsageMock from '#/endpoints/organizationServiceUsage.mocks'
import envStore from '#/envStore'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import StepSelectLanguage from './StepSelectLanguage'

/**
 * The step where the user picks the source language and then chooses between transcribing manually and
 * automatically. Whether the automatic option is possible at all is decided by the tab that renders this
 * step, so here it arrives as props.
 */
const meta: Meta<typeof StepSelectLanguage> = {
  title: 'Components/StepSelectLanguage',
  component: StepSelectLanguage,
  decorators: [queryClientDecorator],
  parameters: {
    msw: {
      handlers: [languagesMock, languageDetailMock, organizationServiceUsageMock()],
    },
    a11y: { disable: true },
  },
  // We need `asr_mt_features_enabled` from `/environment`
  beforeEach: async () => {
    await waitFor(() => expect(envStore.isReady).toBe(true))
  },
  args: {
    onBack: fn(),
    onNext: fn(),
    onLimitExceeded: fn(),
    setLanguageCode: fn(),
    usageType: UsageLimitTypes.TRANSCRIPTION,
    automaticServiceType: 'transcript',
    // Language is preselected for all stories
    languageCode: 'en',
    suggestedLanguages: [],
    titleOverride: 'Please select the original language of the audio',
    singleManualButtonLabel: 'transcribe',
    disableAutomatic: false,
  },
}

export default meta

type Story = StoryObj<typeof StepSelectLanguage>

export const Default: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    // The button enables itself only after it confirms the language has a transcription service.
    await waitFor(() => expect(canvas.getByRole('button', { name: 'automatic' })).toBeEnabled())
    await expect(canvas.getByRole('button', { name: 'manual' })).toBeEnabled()
    await expect(canvas.queryByRole('alert')).toBeNull()
  },
}
