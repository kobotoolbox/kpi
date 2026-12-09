import { MantineProvider } from '@mantine/core'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { ActionEnum } from '#/api/models/actionEnum'
import { useAssetsAdvancedFeaturesBulkActionsCreate } from '#/api/react-query/survey-data'
import {
  type TranscriptionServiceChoice,
  useTranscriptionService,
} from '#/components/languages/useTranscriptionService'
import { BulkTranscriptionModal } from './BulkTranscriptionModal'

jest.mock('@tanstack/react-query', () => ({ useQueryClient: () => ({ invalidateQueries: jest.fn() }) }))

jest.mock('#/api/react-query/survey-data', () => {
  return {
    getAssetsAdvancedFeaturesBulkActionsListQueryKey: jest.fn(() => ['bulk-actions']),
    useAssetsAdvancedFeaturesBulkActionsCreate: jest.fn(),
    useAssetsAdvancedFeaturesList: jest.fn(() => ({ data: undefined })),
  }
})

jest.mock('#/api/react-query/user-team-organization-usage', () => {
  return {
    getOrganizationsServiceUsageRetrieveQueryKey: jest.fn(() => ['usage']),
    useOrganizationsServiceUsageRetrieve: jest.fn(() => ({ data: undefined, isLoading: false })),
  }
})

jest.mock('#/components/languages/useTranscriptionService', () => {
  return { useTranscriptionService: jest.fn() }
})

// Picks French on click
jest.mock('#/components/languages/LanguageSelector', () => {
  return {
    __esModule: true,
    default: (props: { onLanguageChange: (language: string | null) => void }) => (
      <button type='button' onClick={() => props.onLanguageChange('fr')}>
        pick French
      </button>
    ),
  }
})

// Shows which service it was asked for
jest.mock('#/components/languages/RegionSelector', () => {
  return {
    __esModule: true,
    default: (props: { serviceCode: string }) => (
      <div data-testid='region-selector' data-service-code={props.serviceCode} />
    ),
  }
})

// These pull the whole icon set, which jest can't load
jest.mock('#/components/common/ActionIcon', () => ({ __esModule: true, default: () => null }))
jest.mock('#/components/common/alert', () => ({
  __esModule: true,
  default: (props: { children: ReactNode }) => <div role='alert'>{props.children}</div>,
}))
jest.mock('#/components/common/ButtonNew', () => ({
  __esModule: true,
  default: (props: { children: ReactNode; disabled?: boolean; onClick?: () => void }) => (
    <button type='button' disabled={props.disabled} onClick={props.onClick}>
      {props.children}
    </button>
  ),
}))
jest.mock('#/components/submissions/BulkProcessingModals/BulkProcessingWarningModal', () => {
  return { BulkProcessingWarningModal: () => null }
})
jest.mock('../alerts/BulkProcessingAlerts', () => ({ __esModule: true, default: () => null }))

// Alerts, durations and quota are not what these tests are about
jest.mock('../alerts/useBulkProcessingAlerts', () => {
  return {
    useBulkProcessingAlerts: () => ({
      activeAlerts: [],
      hasErrors: false,
      hasBlockingError: false,
      eligibleSubmissions: [],
      eligibleSubmissionUuids: ['uuid-1', 'uuid-2'],
    }),
  }
})
jest.mock('#/components/submissions/useCalculateAudioDuration.hook', () => {
  return { useCalculateAudioDuration: () => ({ duration: 0, isLoading: false, isError: false }) }
})
jest.mock('#/components/submissions/bulkProcessingUtils', () => ({ hasTranscriptInAnyLanguage: () => false }))

// These load the session store, which calls the API
jest.mock('#/components/processing/common/utils', () => ({ getSuggestedLanguages: () => [] }))
jest.mock('#/components/processing/processingUtils', () => {
  return { getSupplementalPathParts: (xpath: string) => ({ sourceRowPath: xpath }) }
})
jest.mock('#/stores/useProfile', () => ({ useProfile: () => ({ isPending: true }) }))
jest.mock('#/envStore', () => ({ __esModule: true, default: { data: { support_url: 'https://support.test/' } } }))
jest.mock('#/account/routes.constants', () => ({ ACCOUNT_ROUTES: { ADD_ONS: '/add-ons' } }))
jest.mock('#/utils', () => {
  return { formatTimeFromSeconds: () => '0:00', getSubmissionRootUuid: () => 'root-uuid', notify: jest.fn() }
})

const XPATH = 'group/audio'
const GEMINI: TranscriptionServiceChoice = { code: 'gemini', actionId: ActionEnum.automatic_gemini_transcription }
const GOOGLE: TranscriptionServiceChoice = { code: 'goog', actionId: ActionEnum.automatic_google_transcription }

const createBulkTranscription = jest.fn()
const refetchService = jest.fn()

/** Renders the modal, where given service transcribes French and no language is picked yet. */
function renderModal(frenchService: TranscriptionServiceChoice | undefined, isError = false, isLoading = false) {
  ;(useTranscriptionService as jest.Mock).mockImplementation((languageCode: string) => {
    return {
      service: languageCode === 'fr' ? frenchService : undefined,
      isLoading: languageCode === 'fr' && isLoading,
      isError: languageCode === 'fr' && isError,
      refetch: refetchService,
    }
  })
  render(
    <MantineProvider>
      <BulkTranscriptionModal
        fieldXpath={XPATH}
        assetUid='aAsset'
        selectedSubmissions={[]}
        selectedRowsCount={2}
        showWarningModal={false}
        activeBulkActions={[]}
        onRequestClose={jest.fn()}
        onSuccess={jest.fn()}
      />
    </MantineProvider>,
  )
  return screen.getByRole('button', { name: 'Start transcription' }) as HTMLButtonElement
}

describe('BulkTranscriptionModal', () => {
  beforeEach(() => {
    jest.clearAllMocks()
    ;(useAssetsAdvancedFeaturesBulkActionsCreate as jest.Mock).mockReturnValue({
      mutate: createBulkTranscription,
      isPending: false,
    })
  })

  it('starts the bulk action of the service that transcribes the selected language', () => {
    const startButton = renderModal(GEMINI)
    fireEvent.click(screen.getByRole('button', { name: 'pick French' }))

    chai.expect(screen.getByTestId('region-selector').getAttribute('data-service-code')).to.equal('gemini')
    fireEvent.click(startButton)

    chai.expect(createBulkTranscription.mock.calls).to.have.length(1)
    chai.expect(createBulkTranscription.mock.calls[0][0]).to.deep.equal({
      uidAsset: 'aAsset',
      data: {
        action_id: ActionEnum.automatic_gemini_transcription,
        question_xpath: XPATH,
        submission_uuids: ['uuid-1', 'uuid-2'],
        auto_accept: false,
        params: { language: 'fr', locale: undefined },
      },
    })
  })

  it('keeps using Google for a language that Google transcribes', () => {
    const startButton = renderModal(GOOGLE)
    fireEvent.click(screen.getByRole('button', { name: 'pick French' }))

    chai.expect(screen.getByTestId('region-selector').getAttribute('data-service-code')).to.equal('goog')
    fireEvent.click(startButton)

    chai
      .expect(createBulkTranscription.mock.calls[0][0].data.action_id)
      .to.equal(ActionEnum.automatic_google_transcription)
  })

  it('asks for the service of the selected language only', () => {
    renderModal(GEMINI)
    chai.expect((useTranscriptionService as jest.Mock).mock.calls.at(-1)).to.deep.equal([''])

    fireEvent.click(screen.getByRole('button', { name: 'pick French' }))
    chai.expect((useTranscriptionService as jest.Mock).mock.calls.at(-1)).to.deep.equal(['fr'])
  })

  it('cannot start while no service is known for the selected language', () => {
    const startButton = renderModal(undefined)
    fireEvent.click(screen.getByRole('button', { name: 'pick French' }))

    chai.expect(startButton.disabled).to.equal(true)
    fireEvent.click(startButton)
    chai.expect(createBulkTranscription.mock.calls).to.have.length(0)
  })

  it('tells when no service transcribes the selected language', () => {
    const startButton = renderModal(undefined)
    chai.expect(screen.queryByRole('alert')).to.equal(null)

    fireEvent.click(screen.getByRole('button', { name: 'pick French' }))

    chai.expect(startButton.disabled).to.equal(true)
    chai.expect(screen.getByRole('alert').textContent).to.contain('not available for this language')
    chai.expect(screen.queryByRole('button', { name: 'Retry' })).to.equal(null)
  })

  it('says nothing about the language while its service is loading or when a service is known', () => {
    renderModal(undefined, false, true)
    fireEvent.click(screen.getByRole('button', { name: 'pick French' }))
    chai.expect(screen.queryByRole('alert')).to.equal(null)

    cleanup()
    renderModal(GEMINI)
    fireEvent.click(screen.getByRole('button', { name: 'pick French' }))
    chai.expect(screen.queryByRole('alert')).to.equal(null)
  })

  it('tells when the service could not be loaded, and lets retry', () => {
    const startButton = renderModal(undefined, true)
    chai.expect(screen.queryByRole('alert')).to.equal(null)

    fireEvent.click(screen.getByRole('button', { name: 'pick French' }))

    chai.expect(startButton.disabled).to.equal(true)
    chai.expect(screen.getByRole('alert').textContent).to.contain('Failed to load the transcription service')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    chai.expect(refetchService.mock.calls).to.have.length(1)
  })
})
