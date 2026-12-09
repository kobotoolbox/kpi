import { MantineProvider } from '@mantine/core'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { type ReactNode, useEffect } from 'react'
import { ActionEnum } from '#/api/models/actionEnum'
import type { AdvancedFeatureResponse } from '#/api/models/advancedFeatureResponse'
import type { DataResponse } from '#/api/models/dataResponse'
import {
  useAssetsAdvancedFeaturesCreate,
  useAssetsAdvancedFeaturesPartialUpdate,
  useAssetsDataSupplementPartialUpdate,
} from '#/api/react-query/survey-data'
import {
  type TranscriptionServiceChoice,
  useTranscriptionService,
} from '#/components/languages/useTranscriptionService'
import type { AssetResponse } from '#/dataInterface'
import StepCreateAutomated from './StepCreateAutomated'

jest.mock('#/api/react-query/other', () => {
  return {
    getLanguagesRetrieveQueryKey: jest.fn(() => ['language']),
    useLanguagesRetrieve: jest.fn(() => ({ data: undefined, isLoading: false })),
  }
})

jest.mock('#/api/react-query/survey-data', () => {
  return {
    useAssetsAdvancedFeaturesCreate: jest.fn(),
    useAssetsAdvancedFeaturesPartialUpdate: jest.fn(),
    useAssetsDataSupplementPartialUpdate: jest.fn(),
  }
})

jest.mock('#/components/languages/useTranscriptionService', () => {
  return { useTranscriptionService: jest.fn() }
})

// Picks a region straight away, and shows which service it was asked for
jest.mock('#/components/languages/RegionSelector', () => {
  return {
    __esModule: true,
    default: (props: { serviceCode: string; onRegionChange: (region: string | null) => void }) => {
      useEffect(() => {
        props.onRegionChange(props.serviceCode ? 'fr-FR' : null)
      }, [props.serviceCode])
      return <div data-testid='region-selector' data-service-code={props.serviceCode} />
    },
  }
})

// These pull the whole icon set, which jest can't load
jest.mock('#/components/common/ActionIcon', () => ({ __esModule: true, default: () => null }))
jest.mock('#/components/common/KoboIcon', () => ({ __esModule: true, default: () => null }))
jest.mock('#/components/common/alert', () => ({
  __esModule: true,
  default: (props: { children: ReactNode }) => <div role='alert'>{props.children}</div>,
}))
jest.mock('#/components/common/ButtonNew', () => ({
  __esModule: true,
  default: (props: { children: ReactNode; onClick: () => void }) => (
    <button type='button' onClick={props.onClick}>
      {props.children}
    </button>
  ),
}))
jest.mock('#/components/processing/common/ConflictingOngoingJobAlert', () => ({
  __esModule: true,
  default: () => null,
}))
jest.mock('#/components/common/button', () => ({
  __esModule: true,
  default: (props: { label: string; isDisabled?: boolean; onClick: () => void }) => (
    <button type='button' disabled={props.isDisabled} onClick={props.onClick}>
      {props.label}
    </button>
  ),
}))

// Loads the session store, which calls the API
jest.mock('#/components/processing/common/utils', () => {
  return { getLatestTranscriptVersionItem: jest.fn() }
})

// The time estimate is not what these tests are about
jest.mock('../transcript.utils', () => ({ secondsToTranscriptionEstimate: jest.fn() }))
jest.mock('../useTranscriptionSourceSeconds', () => ({ useTranscriptionSourceSeconds: () => undefined }))

jest.mock('#/utils', () => {
  return { getSubmissionRootUuid: () => 'root-uuid', notify: jest.fn() }
})

const XPATH = 'group/audio'
const GEMINI: TranscriptionServiceChoice = { code: 'gemini', actionId: ActionEnum.automatic_gemini_transcription }
const GOOGLE: TranscriptionServiceChoice = { code: 'goog', actionId: ActionEnum.automatic_google_transcription }

const createFeature = jest.fn()
const patchFeature = jest.fn()
const createTranscript = jest.fn()
const refetchService = jest.fn()

function mockMutation(hook: unknown, mutateAsync: jest.Mock) {
  ;(hook as jest.Mock).mockReturnValue({ mutateAsync, isPending: false, isSuccess: false })
}

function renderStep(
  service: TranscriptionServiceChoice | undefined,
  advancedFeatures: AdvancedFeatureResponse[] = [],
  isError = false,
  isLoading = false,
) {
  ;(useTranscriptionService as jest.Mock).mockReturnValue({
    service,
    isLoading,
    isError,
    refetch: refetchService,
  })
  render(
    <MantineProvider>
      <StepCreateAutomated
        asset={{ uid: 'aAsset' } as AssetResponse}
        questionXpath={XPATH}
        languageCode='fr'
        submission={{} as DataResponse}
        hasConflictingOngoingJob={false}
        onBack={jest.fn()}
        advancedFeatures={advancedFeatures}
      />
    </MantineProvider>,
  )
  return screen.getByRole('button', { name: 'create transcript' }) as HTMLButtonElement
}

describe('StepCreateAutomated', () => {
  beforeEach(() => {
    jest.clearAllMocks()
    mockMutation(useAssetsAdvancedFeaturesCreate, createFeature)
    mockMutation(useAssetsAdvancedFeaturesPartialUpdate, patchFeature)
    mockMutation(useAssetsDataSupplementPartialUpdate, createTranscript)
  })

  it.each([GEMINI, GOOGLE])('transcribes with the service of the language ($code)', async (service) => {
    const button = renderStep(service)

    chai.expect(screen.getByTestId('region-selector').getAttribute('data-service-code')).to.equal(service.code)
    await waitFor(() => chai.expect(button.disabled).to.equal(false))
    fireEvent.click(button)
    await waitFor(() => chai.expect(createTranscript.mock.calls.length).to.equal(1))

    chai.expect(createFeature.mock.calls[0][0].data).to.deep.equal({
      question_xpath: XPATH,
      action: service.actionId,
      params: [{ language: 'fr' }],
    })
    chai.expect(createTranscript.mock.calls[0][0].data[XPATH]).to.deep.equal({
      [service.actionId]: { language: 'fr', locale: 'fr-FR' },
    })
  })

  it('does not reuse the advanced feature of another service', async () => {
    const googleFeature = {
      uid: 'afGoogle',
      action: ActionEnum.automatic_google_transcription,
      question_xpath: XPATH,
      params: [{ language: 'fr' }],
    } as AdvancedFeatureResponse
    const button = renderStep(GEMINI, [googleFeature])

    await waitFor(() => chai.expect(button.disabled).to.equal(false))
    fireEvent.click(button)
    await waitFor(() => chai.expect(createTranscript.mock.calls.length).to.equal(1))

    chai.expect(createFeature.mock.calls[0][0].data.action).to.equal(ActionEnum.automatic_gemini_transcription)
    chai.expect(patchFeature.mock.calls.length).to.equal(0)
  })

  it('adds the language to the advanced feature of the same service', async () => {
    const geminiFeature = {
      uid: 'afGemini',
      action: ActionEnum.automatic_gemini_transcription,
      question_xpath: XPATH,
      params: [{ language: 'en' }],
    } as AdvancedFeatureResponse
    const button = renderStep(GEMINI, [geminiFeature])

    await waitFor(() => chai.expect(button.disabled).to.equal(false))
    fireEvent.click(button)
    await waitFor(() => chai.expect(createTranscript.mock.calls.length).to.equal(1))

    chai.expect(createFeature.mock.calls.length).to.equal(0)
    chai.expect(patchFeature.mock.calls[0][0].uidAdvancedFeature).to.equal('afGemini')
    chai.expect(patchFeature.mock.calls[0][0].data.action).to.equal(ActionEnum.automatic_gemini_transcription)
    chai.expect(patchFeature.mock.calls[0][0].data.params).to.deep.equal([{ language: 'en' }, { language: 'fr' }])
  })

  it('cannot start when no service transcribes the language', () => {
    const button = renderStep(undefined)

    chai.expect(button.disabled).to.equal(true)
    fireEvent.click(button)
    chai.expect(createFeature.mock.calls.length).to.equal(0)
    chai.expect(createTranscript.mock.calls.length).to.equal(0)
    chai.expect(screen.getByRole('alert').textContent).to.contain('not available for this language')
    chai.expect(screen.queryByRole('button', { name: 'Retry' })).to.equal(null)
  })

  it('says nothing about the language while its service is loading', () => {
    renderStep(undefined, [], false, true)

    chai.expect(screen.queryByRole('alert')).to.equal(null)
  })

  it('tells when the service could not be loaded, and lets retry', () => {
    const button = renderStep(undefined, [], true)

    chai.expect(button.disabled).to.equal(true)
    chai.expect(screen.getByRole('alert').textContent).to.contain('Failed to load the transcription service')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    chai.expect(refetchService.mock.calls).to.have.length(1)
  })

  it('shows no alert when the service is known', () => {
    renderStep(GOOGLE)

    chai.expect(screen.queryByRole('alert')).to.equal(null)
  })
})
