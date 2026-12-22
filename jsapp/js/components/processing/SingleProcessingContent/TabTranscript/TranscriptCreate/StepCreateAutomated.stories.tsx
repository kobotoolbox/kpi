import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { http, HttpResponse, delay } from 'msw'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { ActionEnum } from '#/api/models/actionEnum'
import type { AdvancedFeatureResponse } from '#/api/models/advancedFeatureResponse'
import type { DataResponse } from '#/api/models/dataResponse'
import type { LanguageListTranscriptionServicesItem } from '#/api/models/languageListTranscriptionServicesItem'
import { getLanguagesListMockHandler, getLanguagesRetrieveMockHandler } from '#/api/react-query/other/msw'
import {
  getAssetsAdvancedFeaturesCreateMockHandler,
  getAssetsAdvancedFeaturesCreateResponseMock,
  getAssetsAdvancedFeaturesPartialUpdateMockHandler,
  getAssetsAdvancedFeaturesPartialUpdateResponseMock,
  getAssetsDataSupplementPartialUpdateMockHandler,
} from '#/api/react-query/survey-data/msw'
import type { AssetResponse } from '#/dataInterface'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import { SUBSEQUENCES_SCHEMA_VERSION } from '../../../common/constants'
import { buildAutomaticTranscriptSupplement, buildAutomaticTranscriptVersion } from '../transcript.mocks'
import StepCreateAutomated from './StepCreateAutomated'

const XPATH = 'group/audio'
const LANGUAGES_LIST_URL = '*/api/v2/languages{/}?'

const GEMINI: LanguageListTranscriptionServicesItem = {
  code: 'gemini',
  name: 'Gemini',
  priority: 1,
  action_id: ActionEnum.automatic_gemini_transcription,
}
const GOOGLE: LanguageListTranscriptionServicesItem = {
  code: 'goog',
  name: 'Google',
  priority: 2,
  action_id: ActionEnum.automatic_google_transcription,
}

// Bodies of the requests the step sends
const createFeature = fn()
const patchFeature = fn()
const createTranscript = fn()

/** French, as the languages list gives it: its transcription services by priority. */
function languagesList(services: LanguageListTranscriptionServicesItem[]) {
  return getLanguagesListMockHandler({
    count: 1,
    next: null,
    previous: null,
    results: [
      {
        name: 'French',
        code: 'fr',
        featured: true,
        transcription_services: services,
        translation_services: [],
        url: '/api/v2/languages/fr/',
      },
    ],
  })
}

/** French, as the language detail gives it: one region, for both services, which the region selector picks. */
const languageDetail = getLanguagesRetrieveMockHandler({
  name: 'French',
  code: 'fr',
  featured: true,
  regions: [{ code: 'fr-FR', name: 'France' }],
  transcription_services: { goog: { 'fr-FR': 'fr-FR' }, gemini: { 'fr-FR': 'fr-FR' } },
  translation_services: {},
})

const mutationHandlers = [
  getAssetsAdvancedFeaturesCreateMockHandler(async ({ request }) => {
    createFeature(await request.json())
    return getAssetsAdvancedFeaturesCreateResponseMock()
  }),
  getAssetsAdvancedFeaturesPartialUpdateMockHandler(async ({ request, params }) => {
    patchFeature(params.uidAdvancedFeature, await request.json())
    return getAssetsAdvancedFeaturesPartialUpdateResponseMock()
  }),
  getAssetsDataSupplementPartialUpdateMockHandler(async ({ request }) => {
    createTranscript(await request.json())
    return buildAutomaticTranscriptSupplement(XPATH, [buildAutomaticTranscriptVersion('2026-01-01T00:00:00Z')])
  }),
]

function advancedFeature(action: ActionEnum, languages: string[]) {
  return {
    uid: `af-${action}`,
    action,
    question_xpath: XPATH,
    params: languages.map((language) => {
      return { language }
    }),
  } as AdvancedFeatureResponse
}

const meta: Meta<typeof StepCreateAutomated> = {
  title: 'Components/Processing_StepCreateAutomated',
  component: StepCreateAutomated,
  tags: ['!autodocs'],
  decorators: [queryClientDecorator],
  args: {
    asset: { uid: 'aAsset' } as AssetResponse,
    questionXpath: XPATH,
    languageCode: 'fr',
    // No attachment, so no time estimate: it isn't what these stories are about
    submission: { _uuid: 'uuid:submission' } as DataResponse,
    hasConflictingOngoingJob: false,
    onBack: fn(),
    advancedFeatures: [],
  },
  beforeEach: () => {
    createFeature.mockClear()
    patchFeature.mockClear()
    createTranscript.mockClear()
  },
}

export default meta

type Story = StoryObj<typeof StepCreateAutomated>

// The step renders nothing once the transcript is requested, so there is nothing to snapshot
const REQUESTS_TRANSCRIPT = { chromatic: { disableSnapshot: true } }

/** Waits for the service and the region, so the transcription can start. */
async function waitUntilReady(canvasElement: HTMLElement) {
  const button = within(canvasElement).getByRole('button', { name: 'create transcript' })
  await waitFor(() => expect(button).toBeEnabled())
  return button
}

/** Starts the transcription once the step is ready. */
async function clickCreate(canvasElement: HTMLElement) {
  await userEvent.click(await waitUntilReady(canvasElement))
  await waitFor(() => expect(createTranscript).toHaveBeenCalledTimes(1))
}

/** Service and region picked: the step as it looks right before the transcript is requested. */
export const Ready: Story = {
  parameters: {
    a11y: { disable: true },
    msw: { handlers: [languagesList([GEMINI, GOOGLE]), languageDetail] },
  },
  play: async ({ canvasElement }) => {
    await waitUntilReady(canvasElement)
  },
}

/**
 * Gemini comes first for French, so it's the one used. The question already has a Google feature, which is left
 * alone: a feature of its own is created for Gemini.
 */
export const FirstServiceOfTheLanguage: Story = {
  args: { advancedFeatures: [advancedFeature(ActionEnum.automatic_google_transcription, ['fr'])] },
  parameters: {
    ...REQUESTS_TRANSCRIPT,
    msw: { handlers: [languagesList([GEMINI, GOOGLE]), languageDetail, ...mutationHandlers] },
  },
  play: async ({ canvasElement }) => {
    await clickCreate(canvasElement)

    await expect(createFeature).toHaveBeenCalledWith({
      question_xpath: XPATH,
      action: ActionEnum.automatic_gemini_transcription,
      params: [{ language: 'fr' }],
    })
    await expect(patchFeature).not.toHaveBeenCalled()
    await expect(createTranscript).toHaveBeenCalledWith({
      _version: SUBSEQUENCES_SCHEMA_VERSION,
      [XPATH]: { [ActionEnum.automatic_gemini_transcription]: { language: 'fr', locale: 'fr-FR' } },
    })
  },
}

/** Only Google transcribes French: same as before services were picked per language. */
export const GoogleOnly: Story = {
  parameters: {
    ...REQUESTS_TRANSCRIPT,
    msw: { handlers: [languagesList([GOOGLE]), languageDetail, ...mutationHandlers] },
  },
  play: async ({ canvasElement }) => {
    await clickCreate(canvasElement)

    await expect(createFeature).toHaveBeenCalledWith({
      question_xpath: XPATH,
      action: ActionEnum.automatic_google_transcription,
      params: [{ language: 'fr' }],
    })
    await expect(createTranscript).toHaveBeenCalledWith({
      _version: SUBSEQUENCES_SCHEMA_VERSION,
      [XPATH]: { [ActionEnum.automatic_google_transcription]: { language: 'fr', locale: 'fr-FR' } },
    })
  },
}

/** The question has a Gemini feature for English, so French is added to it rather than a new one created. */
export const AddsLanguageToTheFeatureOfTheService: Story = {
  args: { advancedFeatures: [advancedFeature(ActionEnum.automatic_gemini_transcription, ['en'])] },
  parameters: {
    ...REQUESTS_TRANSCRIPT,
    msw: { handlers: [languagesList([GEMINI, GOOGLE]), languageDetail, ...mutationHandlers] },
  },
  play: async ({ canvasElement }) => {
    await clickCreate(canvasElement)

    await expect(createFeature).not.toHaveBeenCalled()
    await expect(patchFeature).toHaveBeenCalledWith(`af-${ActionEnum.automatic_gemini_transcription}`, {
      question_xpath: XPATH,
      action: ActionEnum.automatic_gemini_transcription,
      params: [{ language: 'en' }, { language: 'fr' }],
    })
  },
}

/** No service transcribes French: the step says so instead of leaving the button disabled with no reason. */
export const LanguageUnsupported: Story = {
  parameters: { msw: { handlers: [languagesList([]), languageDetail, ...mutationHandlers] } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(
      await canvas.findByText('Automatic transcription is not available for this language. Please select another one.'),
    ).toBeVisible()
    await expect(canvas.getByRole('button', { name: 'create transcript' })).toBeDisabled()
    await expect(canvas.queryByRole('button', { name: 'Retry' })).toBeNull()
  },
}

/** The services of the language are still loading: nothing is said about the language yet. */
export const ServiceLoading: Story = {
  parameters: {
    msw: {
      handlers: [
        http.get(LANGUAGES_LIST_URL, async () => {
          await delay('infinite')
        }),
        languageDetail,
        ...mutationHandlers,
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('button', { name: 'create transcript' })).toBeDisabled()
    await expect(canvas.queryByText(/not available for this language/)).toBeNull()
    await expect(canvas.queryByText(/Failed to load the transcription service/)).toBeNull()
  },
}

// Flipped by the play function rather than counted, as the step can refetch before Retry is clicked
let isListFailing = true

/** The languages request fails until Retry. Retry loads the service, and the transcription can start. */
export const ServiceLoadFailed: Story = {
  beforeEach: () => {
    isListFailing = true
  },
  parameters: {
    ...REQUESTS_TRANSCRIPT,
    msw: {
      handlers: [
        http.get(LANGUAGES_LIST_URL, () => (isListFailing ? new HttpResponse(null, { status: 500 }) : undefined)),
        languagesList([GOOGLE]),
        languageDetail,
        ...mutationHandlers,
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText('Failed to load the transcription service for this language.')).toBeVisible()
    await expect(canvas.getByRole('button', { name: 'create transcript' })).toBeDisabled()

    isListFailing = false
    await userEvent.click(canvas.getByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(canvas.queryByText(/Failed to load the transcription service/)).toBeNull())
    await clickCreate(canvasElement)
    await expect(createTranscript).toHaveBeenCalledWith({
      _version: SUBSEQUENCES_SCHEMA_VERSION,
      [XPATH]: { [ActionEnum.automatic_google_transcription]: { language: 'fr', locale: 'fr-FR' } },
    })
  },
}
