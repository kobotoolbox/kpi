import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import React from 'react'
import type { DataResponse } from '#/api/models/dataResponse'
import { assetsAttachmentsAudioDurationCreate } from '#/api/react-query/survey-data'
import {
  buildSubmissionWithAttachments,
  mockAudioDurationResponse,
} from '#/components/submissions/useCalculateAudioDuration.mocks'
import type { AssetResponse } from '#/dataInterface'
import { useTranscriptionSourceSeconds } from './useTranscriptionSourceSeconds'

jest.mock('#/api/react-query/survey-data', () => {
  return { assetsAttachmentsAudioDurationCreate: jest.fn() }
})

// Both stores send a request on import. It fails in jsdom soon after and breaks the suite if a test is still running.
jest.mock('#/envStore', () => ({ __esModule: true, default: { data: {} } }))
jest.mock('#/stores/profile', () => ({ __esModule: true, default: {} }))

const createMock = assetsAttachmentsAudioDurationCreate as jest.MockedFunction<
  typeof assetsAttachmentsAudioDurationCreate
>

const asset = { uid: 'asset-1' } as AssetResponse
const submission = buildSubmissionWithAttachments([{ uid: 'a' }]) as unknown as DataResponse

function renderSourceSeconds(xpath = 'audio_q') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderHook(() => useTranscriptionSourceSeconds(asset, xpath, submission), {
    wrapper: ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>,
  })
}

describe('useTranscriptionSourceSeconds', () => {
  beforeEach(() => {
    jest.resetAllMocks()
  })

  it('is undefined while loading, then the backend seconds', async () => {
    createMock.mockResolvedValue(mockAudioDurationResponse({ attachments: [{ uid: 'a', seconds: 42 }], total: 42 }))
    const { result } = renderSourceSeconds()

    chai.expect(result.current).to.be.undefined
    await waitFor(() => chai.expect(result.current).to.equal(42))
  })

  it('is null when the backend could not read the length', async () => {
    createMock.mockResolvedValue(mockAudioDurationResponse({ attachments: [{ uid: 'a', seconds: null }], total: 0 }))
    const { result } = renderSourceSeconds()

    await waitFor(() => chai.expect(result.current).to.be.null)
  })

  it('is null when the request fails', async () => {
    createMock.mockRejectedValue(new Error('boom'))
    const { result } = renderSourceSeconds()

    await waitFor(() => chai.expect(result.current).to.be.null)
  })

  it('is null without a request when the question has no attachment', () => {
    const { result } = renderSourceSeconds('other_question')

    chai.expect(result.current).to.be.null
    chai.expect(createMock.mock.calls.length).to.equal(0)
  })
})
