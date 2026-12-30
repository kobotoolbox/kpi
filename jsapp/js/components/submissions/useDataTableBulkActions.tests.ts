import { renderHook } from '@testing-library/react'
import { ActionIdEnum } from '#/api/models/actionIdEnum'
import type { AssetsAdvancedFeaturesBulkActionsListParams } from '#/api/models/assetsAdvancedFeaturesBulkActionsListParams'
import type { BulkActionResponse } from '#/api/models/bulkActionResponse'
import { BulkActionResponseStatusEnum } from '#/api/models/bulkActionResponseStatusEnum'
import {
  getAssetsAdvancedFeaturesBulkActionsListQueryKey,
  useAssetsAdvancedFeaturesBulkActionsList,
} from '#/api/react-query/survey-data'
import { getAssetsAdvancedFeaturesBulkActionsRetrieveResponseMock } from '#/api/react-query/survey-data/msw'
import { useProfile } from '#/stores/useProfile'
import { getBulkActionsPollingIntervalMs, useDataTableBulkActions } from './useDataTableBulkActions'

jest.mock('#/api/react-query/survey-data', () => {
  const actual = jest.requireActual('#/api/react-query/survey-data')
  return {
    ...actual,
    getAssetsAdvancedFeaturesBulkActionsListQueryKey: jest.fn(
      (uidAsset: string, params?: AssetsAdvancedFeaturesBulkActionsListParams) =>
        ['api', 'v2', 'assets', uidAsset, 'advanced-features', 'bulk-actions', ...(params ? [params] : [])] as const,
    ),
    useAssetsAdvancedFeaturesBulkActionsList: jest.fn(),
  }
})

jest.mock('#/stores/useProfile', () => {
  return {
    useProfile: jest.fn(),
  }
})

jest.mock('#/envStore', () => {
  return {
    __esModule: true,
    default: {
      data: {
        asr_mt_features_enabled: true,
      },
    },
  }
})

// Use Orval-generated mock factory for type-safe bulk action mocks
function buildBulkAction(
  status: BulkActionResponseStatusEnum,
  createdByUsername: string,
  overrides: Partial<BulkActionResponse> = {},
): BulkActionResponse {
  return getAssetsAdvancedFeaturesBulkActionsRetrieveResponseMock({
    uid: `bulk-${status}-${createdByUsername}`,
    status,
    action_id: ActionIdEnum.automatic_google_transcription,
    question_xpath: 'Your_name',
    submission_uuids: ['submission-1'],
    params: {
      language: 'fr',
    },
    progress: 0,
    created_by: {
      username: createdByUsername,
    },
    date_created: '2026-01-01T00:00:00Z',
    date_modified: '2026-01-01T00:00:00Z',
    ...overrides,
  })
}

describe('useDataTableBulkActions', () => {
  const useProfileMock = useProfile as jest.MockedFunction<typeof useProfile>
  const useBulkActionsListMock = useAssetsAdvancedFeaturesBulkActionsList as jest.MockedFunction<
    typeof useAssetsAdvancedFeaturesBulkActionsList
  >
  const getBulkActionsListQueryKeyMock = getAssetsAdvancedFeaturesBulkActionsListQueryKey as jest.MockedFunction<
    typeof getAssetsAdvancedFeaturesBulkActionsListQueryKey
  >
  const envStore = require('#/envStore').default as { data: { asr_mt_features_enabled: boolean } }

  function mockSession(username: string | undefined, isPending = false) {
    // Hook only needs username and pending state; the remaining methods are stubbed.
    useProfileMock.mockReturnValue({
      currentLoggedAccount: { username } as ReturnType<typeof useProfile>['currentLoggedAccount'],
      isPending,
      refreshAccount: jest.fn(),
    })
  }

  function mockBulkActions(results: BulkActionResponse[] | undefined) {
    // Return only the shape consumed by useDataTableBulkActions.
    useBulkActionsListMock.mockReturnValue({
      data: results
        ? {
            status: 200,
            data: { results },
          }
        : undefined,
    } as ReturnType<typeof useAssetsAdvancedFeaturesBulkActionsList>)
  }

  beforeEach(() => {
    jest.resetAllMocks()
    getBulkActionsListQueryKeyMock.mockImplementation(
      (uidAsset: string | undefined | null, params?: AssetsAdvancedFeaturesBulkActionsListParams) =>
        ['api', 'v2', 'assets', uidAsset, 'advanced-features', 'bulk-actions', ...(params ? [params] : [])] as const,
    )
    envStore.data.asr_mt_features_enabled = true
  })

  it('returns no active actions and false when ASR/MT features are disabled in env', () => {
    envStore.data.asr_mt_features_enabled = false
    mockSession('zefir')
    mockBulkActions([
      buildBulkAction(BulkActionResponseStatusEnum.in_progress, 'other-user'),
      buildBulkAction(BulkActionResponseStatusEnum.pending, 'other-user'),
    ])

    const { result } = renderHook(() => useDataTableBulkActions('asset-123'))

    chai.expect(result.current.activeBulkActions).to.deep.equal([])
    chai.expect(result.current.hasActiveBulkActionsCreatedByCurrentUser).to.equal(false)
  })

  it('disables the bulk actions query when ASR/MT features are disabled in env', () => {
    envStore.data.asr_mt_features_enabled = false
    mockSession('zefir')
    mockBulkActions(undefined)

    renderHook(() => useDataTableBulkActions('asset-123'))

    const options = useBulkActionsListMock.mock.calls[0][2]
    chai.expect(options?.query?.enabled).to.equal(false)
  })

  it('enables the bulk actions query when ASR/MT features are enabled and asset uid is present', () => {
    mockSession('zefir')
    mockBulkActions(undefined)

    renderHook(() => useDataTableBulkActions('asset-123'))

    const options = useBulkActionsListMock.mock.calls[0][2]
    chai.expect(options?.query?.enabled).to.equal(true)
  })

  it('filters to pending/in-progress actions and returns true when current user has an active action', () => {
    mockSession('zefir')
    mockBulkActions([
      buildBulkAction(BulkActionResponseStatusEnum.pending, 'zefir'),
      buildBulkAction(BulkActionResponseStatusEnum.in_progress, 'other-user'),
      buildBulkAction(BulkActionResponseStatusEnum.complete, 'other-user'),
    ])

    const { result } = renderHook(() => useDataTableBulkActions('asset-123'))

    chai.expect(result.current.activeBulkActions).to.have.length(2)
    chai
      .expect(result.current.activeBulkActions.map((action) => action.status))
      .to.deep.equal([BulkActionResponseStatusEnum.pending, BulkActionResponseStatusEnum.in_progress])
    chai.expect(result.current.hasActiveBulkActionsCreatedByCurrentUser).to.equal(true)
  })

  it('returns true when all active actions were created by current user', () => {
    mockSession('zefir')
    mockBulkActions([
      buildBulkAction(BulkActionResponseStatusEnum.pending, 'zefir'),
      buildBulkAction(BulkActionResponseStatusEnum.in_progress, 'zefir'),
    ])

    const { result } = renderHook(() => useDataTableBulkActions('asset-123'))

    chai.expect(result.current.activeBulkActions).to.have.length(2)
    chai.expect(result.current.hasActiveBulkActionsCreatedByCurrentUser).to.equal(true)
  })

  it('returns false when current username is not available yet', () => {
    mockSession(undefined, true)
    mockBulkActions([buildBulkAction(BulkActionResponseStatusEnum.in_progress, 'other-user')])

    const { result } = renderHook(() => useDataTableBulkActions('asset-123'))

    chai.expect(result.current.activeBulkActions).to.have.length(1)
    chai.expect(result.current.hasActiveBulkActionsCreatedByCurrentUser).to.equal(false)
  })

  it('returns true for hasActiveBulkActionsCreatedByCurrentUser when current user has active actions', () => {
    mockSession('zefir')
    mockBulkActions([buildBulkAction(BulkActionResponseStatusEnum.in_progress, 'zefir')])

    const { result } = renderHook(() => useDataTableBulkActions('asset-123'))

    chai.expect(result.current.activeBulkActions).to.have.length(1)
    chai.expect(result.current.hasActiveBulkActionsCreatedByCurrentUser).to.equal(true)
  })

  it('returns false for hasActiveBulkActionsCreatedByCurrentUser when only other users have active actions', () => {
    mockSession('zefir')
    mockBulkActions([buildBulkAction(BulkActionResponseStatusEnum.in_progress, 'other-user')])

    const { result } = renderHook(() => useDataTableBulkActions('asset-123'))

    chai.expect(result.current.activeBulkActions).to.have.length(1)
    chai.expect(result.current.hasActiveBulkActionsCreatedByCurrentUser).to.equal(false)
  })

  it('returns false poll interval when there are no active bulk actions', () => {
    chai.expect(getBulkActionsPollingIntervalMs([])).to.equal(false)
  })

  it('polls transcription at the estimate for a default one-minute file', () => {
    const action = buildBulkAction(BulkActionResponseStatusEnum.in_progress, 'zefir', {
      action_id: ActionIdEnum.automatic_google_transcription,
      submission_uuids: ['s-1'],
    })

    // 60 s * 0.06 + 17
    chai.expect(getBulkActionsPollingIntervalMs([action])).to.equal(21000)
  })

  it('uses a bounded fixed interval for translation polling', () => {
    const action = buildBulkAction(BulkActionResponseStatusEnum.in_progress, 'zefir', {
      action_id: ActionIdEnum.automatic_google_translation,
      submission_uuids: ['s-1', 's-2', 's-3'],
    })

    chai.expect(getBulkActionsPollingIntervalMs([action])).to.equal(8000)
  })
})
