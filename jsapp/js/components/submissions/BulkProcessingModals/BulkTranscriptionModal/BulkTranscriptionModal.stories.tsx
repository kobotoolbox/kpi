import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { http, HttpResponse, delay } from 'msw'
import { withRouter } from 'storybook-addon-remix-react-router'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { ActionEnum } from '#/api/models/actionEnum'
import type { LanguageListTranscriptionServicesItem } from '#/api/models/languageListTranscriptionServicesItem'
import { getLanguagesListMockHandler, getLanguagesRetrieveMockHandler } from '#/api/react-query/other/msw'
import {
  getAssetsAdvancedFeaturesBulkActionsCreateMockHandler,
  getAssetsAdvancedFeaturesBulkActionsCreateResponseMock,
  getAssetsAdvancedFeaturesListMockHandler,
  getAssetsAttachmentsAudioDurationCreateMockHandler,
} from '#/api/react-query/survey-data/msw'
import {
  getOrganizationsServiceUsageRetrieveMockHandler,
  getOrganizationsServiceUsageRetrieveResponseMock,
} from '#/api/react-query/user-team-organization-usage/msw'
import type { SubmissionAttachment, SubmissionResponse } from '#/dataInterface'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import { BulkTranscriptionModal } from './BulkTranscriptionModal'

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

// Body of the request the modal sends
const createBulkAction = fn()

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

/** The language selector uses the same endpoint, so only the lookup of the service of a language is matched. */
function isServiceLookup(request: Request) {
  return new URL(request.url).searchParams.get('q')?.startsWith('code:')
}

/** French, as the language detail gives it. Each service has its own region, to tell which one the selector lists. */
const languageDetail = getLanguagesRetrieveMockHandler({
  name: 'French',
  code: 'fr',
  featured: true,
  regions: [
    { code: 'fr-CA', name: 'Canada' },
    { code: 'fr-FR', name: 'France' },
  ],
  transcription_services: { goog: { 'fr-FR': 'fr-FR' }, gemini: { 'fr-CA': 'fr-CA' } },
  translation_services: {},
})

const commonHandlers = [
  languageDetail,
  getAssetsAdvancedFeaturesListMockHandler([]),
  getAssetsAttachmentsAudioDurationCreateMockHandler({ attachments: [], total: 90 }),
  // No balances, so no quota alert: it isn't what these stories are about
  getOrganizationsServiceUsageRetrieveMockHandler(
    getOrganizationsServiceUsageRetrieveResponseMock({
      balances: { submission: null, storage_bytes: null, asr_seconds: null, mt_characters: null, llm_requests: null },
    }),
  ),
  getAssetsAdvancedFeaturesBulkActionsCreateMockHandler(async ({ request }) => {
    createBulkAction(await request.json())
    return getAssetsAdvancedFeaturesBulkActionsCreateResponseMock()
  }),
]

function submissionWithAudio(uuid: string) {
  return {
    _uuid: uuid,
    _attachments: [{ uid: `att-${uuid}`, question_xpath: XPATH } as SubmissionAttachment],
  } as SubmissionResponse
}

const meta: Meta<typeof BulkTranscriptionModal> = {
  title: 'Components/BulkTranscriptionModal',
  component: BulkTranscriptionModal,
  tags: ['!autodocs'],
  decorators: [queryClientDecorator, withRouter],
  args: {
    fieldXpath: XPATH,
    assetUid: 'aAsset',
    selectedSubmissions: [submissionWithAudio('uuid-1'), submissionWithAudio('uuid-2')],
    selectedRowsCount: 2,
    showWarningModal: false,
    activeBulkActions: [],
    onRequestClose: fn(),
    onSuccess: fn(),
  },
  parameters: {
    // The theme's blue on white is below the required contrast. Every other rule still applies.
    a11y: { config: { rules: [{ id: 'color-contrast', enabled: false }] } },
  },
  beforeEach: () => {
    createBulkAction.mockClear()
  },
}

export default meta

type Story = StoryObj<typeof BulkTranscriptionModal>

function getStartButton(canvasElement: HTMLElement) {
  return within(canvasElement).getByRole('button', { name: 'Start transcription' })
}

async function pickFrench(canvasElement: HTMLElement) {
  const input = within(canvasElement).getByPlaceholderText('Search or select a language')
  await waitFor(() => expect(input).toBeEnabled())
  await userEvent.click(input)
  // Mantine renders the options in a portal attached to the body
  await userEvent.click(await within(canvasElement.ownerDocument.body).findByRole('option', { name: /French/ }))
}

async function waitForRegion(canvasElement: HTMLElement, region: string) {
  await waitFor(() => expect(within(canvasElement).getByPlaceholderText('Select a region...')).toHaveValue(region))
}

async function clickStart(canvasElement: HTMLElement) {
  const button = getStartButton(canvasElement)
  await waitFor(() => expect(button).toBeEnabled())
  await userEvent.click(button)
  await waitFor(() => expect(createBulkAction).toHaveBeenCalledTimes(1))
}

/** Gemini comes first for French, so the regions and the bulk action are the ones of Gemini. */
export const FirstServiceOfTheLanguage: Story = {
  parameters: { msw: { handlers: [languagesList([GEMINI, GOOGLE]), ...commonHandlers] } },
  play: async ({ canvasElement, args }) => {
    await pickFrench(canvasElement)
    await waitForRegion(canvasElement, 'Canada')
    await clickStart(canvasElement)

    await expect(createBulkAction).toHaveBeenCalledWith({
      action_id: ActionEnum.automatic_gemini_transcription,
      question_xpath: XPATH,
      submission_uuids: ['uuid-1', 'uuid-2'],
      auto_accept: false,
      params: { language: 'fr', locale: 'fr-CA' },
    })
    await waitFor(() => expect(args.onSuccess).toHaveBeenCalled())
  },
}

/** Only Google transcribes French: same as before services were picked per language. */
export const GoogleOnly: Story = {
  parameters: { msw: { handlers: [languagesList([GOOGLE]), ...commonHandlers] } },
  play: async ({ canvasElement }) => {
    await pickFrench(canvasElement)
    await waitForRegion(canvasElement, 'France')
    await clickStart(canvasElement)

    await expect(createBulkAction).toHaveBeenCalledWith({
      action_id: ActionEnum.automatic_google_transcription,
      question_xpath: XPATH,
      submission_uuids: ['uuid-1', 'uuid-2'],
      auto_accept: false,
      params: { language: 'fr', locale: 'fr-FR' },
    })
  },
}

const lookUpService = fn()

/** No service is looked up until a language is picked, and nothing is said about the language. */
export const NoLanguageSelected: Story = {
  beforeEach: () => {
    lookUpService.mockClear()
  },
  parameters: {
    msw: {
      handlers: [
        http.get(LANGUAGES_LIST_URL, ({ request }) => {
          if (isServiceLookup(request)) {
            lookUpService()
          }
        }),
        languagesList([GEMINI, GOOGLE]),
        ...commonHandlers,
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await waitFor(() => expect(canvas.getByPlaceholderText('Search or select a language')).toBeEnabled())
    await expect(getStartButton(canvasElement)).toBeDisabled()
    await expect(canvas.queryByText(/not available for this language/)).toBeNull()
    await expect(lookUpService).not.toHaveBeenCalled()
  },
}

/** No service transcribes French: the modal says so instead of leaving the button disabled with no reason. */
export const LanguageUnsupported: Story = {
  parameters: { msw: { handlers: [languagesList([]), ...commonHandlers] } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await pickFrench(canvasElement)

    await expect(
      await canvas.findByText('Automatic transcription is not available for this language. Please select another one.'),
    ).toBeVisible()
    await expect(getStartButton(canvasElement)).toBeDisabled()
    await expect(canvas.queryByRole('button', { name: 'Retry' })).toBeNull()
  },
}

const lookUpPendingService = fn()

/** The service of the language is still loading: nothing is said about the language yet. */
export const ServiceLoading: Story = {
  beforeEach: () => {
    lookUpPendingService.mockClear()
  },
  parameters: {
    msw: {
      handlers: [
        http.get(LANGUAGES_LIST_URL, async ({ request }) => {
          if (isServiceLookup(request)) {
            lookUpPendingService()
            await delay('infinite')
          }
        }),
        languagesList([GOOGLE]),
        ...commonHandlers,
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await pickFrench(canvasElement)
    await waitFor(() => expect(lookUpPendingService).toHaveBeenCalled())

    await expect(getStartButton(canvasElement)).toBeDisabled()
    await expect(canvas.queryByText(/not available for this language/)).toBeNull()
    await expect(canvas.queryByText(/Failed to load the transcription service/)).toBeNull()
  },
}

// Flipped by the play function rather than counted, as the modal can refetch before Retry is clicked
let isLookupFailing = true

/** Looking up the service fails until Retry. Retry loads it, and the transcription can start. */
export const ServiceLoadFailed: Story = {
  beforeEach: () => {
    isLookupFailing = true
  },
  parameters: {
    msw: {
      handlers: [
        http.get(LANGUAGES_LIST_URL, ({ request }) =>
          isLookupFailing && isServiceLookup(request) ? new HttpResponse(null, { status: 500 }) : undefined,
        ),
        languagesList([GOOGLE]),
        ...commonHandlers,
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await pickFrench(canvasElement)
    await expect(await canvas.findByText('Failed to load the transcription service for this language.')).toBeVisible()
    await expect(getStartButton(canvasElement)).toBeDisabled()

    isLookupFailing = false
    await userEvent.click(canvas.getByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(canvas.queryByText(/Failed to load the transcription service/)).toBeNull())
    await waitForRegion(canvasElement, 'France')
    await clickStart(canvasElement)
    await expect(createBulkAction).toHaveBeenCalledWith(
      expect.objectContaining({ action_id: ActionEnum.automatic_google_transcription }),
    )
  },
}
