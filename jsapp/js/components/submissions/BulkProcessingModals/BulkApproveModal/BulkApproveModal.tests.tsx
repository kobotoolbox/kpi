import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { actions } from '#/actions'
import { ActionIdEnum } from '#/api/models/actionIdEnum'
import type { BulkAcceptRequest } from '#/api/models/bulkAcceptRequest'
import { fetchWithAuth } from '#/api/orval.mutator'
import type { SubmissionResponse, TransxObject } from '#/dataInterface'
import assetDataFactory from '#/endpoints/assetData.factory'
import { themeKobo } from '#/theme'
import { notify } from '#/utils'
import { BulkApproveModal } from './BulkApproveModal'

jest.mock('#/api/orval.mutator', () => ({ __esModule: true, fetchWithAuth: jest.fn() }))
jest.mock('#/actions', () => ({ actions: { resources: { refreshTableSubmissions: jest.fn() } } }))
// Both stores send a request on import. It fails in jsdom soon after and breaks the suite if a test is still running.
jest.mock('#/envStore', () => ({ __esModule: true, default: { data: {} } }))
jest.mock('#/stores/profile', () => ({ __esModule: true, default: {} }))
jest.mock('#/utils', () => ({
  ...jest.requireActual('#/utils'),
  notify: { success: jest.fn(), warning: jest.fn(), error: jest.fn() },
}))

const fetchMock = fetchWithAuth as jest.Mock
const onRequestClose = jest.fn()
const onSuccess = jest.fn()

function buildTranscriptSubmission(id: number, transcript: Partial<TransxObject>) {
  return assetDataFactory(id, {
    _uuid: `uuid-${id}`,
    _supplementalDetails: { q1: { transcript: { languageCode: 'en', value: '', pendingReview: true, ...transcript } } },
  })
}

const googleSubmission = buildTranscriptSubmission(1, { actionId: ActionIdEnum.automatic_google_transcription })
const geminiSubmission = buildTranscriptSubmission(2, { actionId: ActionIdEnum.automatic_gemini_transcription })

const callsOf = (mock: unknown) => (mock as jest.Mock).mock.calls

function getSentRequests(): BulkAcceptRequest[] {
  return fetchMock.mock.calls.map(([, options]) => JSON.parse(options.body))
}

function approve(selectedSubmissions: SubmissionResponse[], fieldXpath = '_supplementalDetails/q1/transcript_en') {
  render(
    <MantineProvider theme={themeKobo}>
      <QueryClientProvider client={new QueryClient()}>
        <BulkApproveModal
          assetUid='asset-1'
          fieldXpath={fieldXpath}
          selectedSubmissions={selectedSubmissions}
          selectedRowsCount={selectedSubmissions.length}
          showWarningModal={false}
          onRequestClose={onRequestClose}
          onSuccess={onSuccess}
        />
      </QueryClientProvider>
    </MantineProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
}

describe('BulkApproveModal', () => {
  beforeEach(() => {
    jest.clearAllMocks()
    fetchMock.mockImplementation((_url, options) =>
      Promise.resolve({ status: 200, data: { accepted_count: JSON.parse(options.body).submission_uids.length } }),
    )
  })

  it('approves Gemini transcripts with the Gemini action', async () => {
    approve([geminiSubmission])

    await waitFor(() => chai.expect(callsOf(onSuccess)).to.have.length(1))
    chai.expect(getSentRequests()).to.deep.equal([
      {
        submission_uids: ['uuid-2'],
        question_xpath: 'q1',
        action_id: 'automatic_gemini_transcription',
        operation: 'accept',
      },
    ])
  })

  it('approves a mixed selection with one request per action and reports the total once', async () => {
    const secondGoogleSubmission = buildTranscriptSubmission(3, {
      actionId: ActionIdEnum.automatic_google_transcription,
    })
    approve([googleSubmission, geminiSubmission, secondGoogleSubmission])

    await waitFor(() => chai.expect(callsOf(onSuccess)).to.have.length(1))
    const sentUidsByAction = getSentRequests().map((request) => [request.action_id, request.submission_uids])
    chai.expect(sentUidsByAction).to.deep.equal([
      ['automatic_google_transcription', ['uuid-1', 'uuid-3']],
      ['automatic_gemini_transcription', ['uuid-2']],
    ])
    chai.expect(callsOf(notify.success)).to.deep.equal([['Successfully approved 3 submission(s)']])
    chai.expect(callsOf(actions.resources.refreshTableSubmissions)).to.have.length(1)
  })

  it('approves translations with a single request', async () => {
    const buildTranslationSubmission = (id: number) =>
      assetDataFactory(id, {
        _uuid: `uuid-${id}`,
        _supplementalDetails: { q1: { translation: { fr: { languageCode: 'fr', value: '', pendingReview: true } } } },
      })
    approve([buildTranslationSubmission(1), buildTranslationSubmission(2)], '_supplementalDetails/q1/translation_fr')

    await waitFor(() => chai.expect(callsOf(onSuccess)).to.have.length(1))
    chai.expect(getSentRequests()).to.deep.equal([
      {
        submission_uids: ['uuid-1', 'uuid-2'],
        question_xpath: 'q1',
        action_id: 'automatic_google_translation',
        language: 'fr',
        operation: 'accept',
      },
    ])
  })

  it('stays open to retry only the submissions of the failed request', async () => {
    fetchMock.mockImplementationOnce(() => Promise.resolve({ status: 200, data: { accepted_count: 1 } }))
    fetchMock.mockImplementationOnce(() => Promise.reject(new Error('boom')))
    approve([googleSubmission, geminiSubmission])

    await screen.findByText('Do you want to approve 1 transcript?')
    chai.expect(callsOf(notify.success)).to.deep.equal([['Successfully approved 1 submission(s)']])
    chai.expect(callsOf(notify.error)).to.deep.equal([['Failed to approve submissions. Please try again.']])
    chai.expect(callsOf(actions.resources.refreshTableSubmissions)).to.have.length(1)
    chai.expect(callsOf(onRequestClose)).to.have.length(0)

    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))

    await waitFor(() => chai.expect(callsOf(onSuccess)).to.have.length(1))
    const retryRequests = getSentRequests().slice(2)
    chai
      .expect(retryRequests.map((request) => [request.action_id, request.submission_uids]))
      .to.deep.equal([['automatic_gemini_transcription', ['uuid-2']]])
  })

  it('stays open when everything fails', async () => {
    fetchMock.mockRejectedValue(new Error('boom'))
    approve([geminiSubmission])

    await waitFor(() => chai.expect(callsOf(notify.error)).to.have.length(1))
    chai.expect(callsOf(onRequestClose)).to.have.length(0)
    chai.expect(callsOf(notify.warning)).to.have.length(0)
  })
})
