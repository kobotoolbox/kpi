import { renderHook } from '@testing-library/react'
import { ActionEnum } from '#/api/models/actionEnum'
import type { LanguageList } from '#/api/models/languageList'
import type { LanguageListTranscriptionServicesItem } from '#/api/models/languageListTranscriptionServicesItem'
import type { LanguagesListParams } from '#/api/models/languagesListParams'
import { useLanguagesList } from '#/api/react-query/other'
import { pickTranscriptionService, useTranscriptionService } from './useTranscriptionService'

jest.mock('#/api/react-query/other', () => {
  return {
    getLanguagesListQueryKey: jest.fn((params?: LanguagesListParams) => ['languages', params]),
    useLanguagesList: jest.fn(),
  }
})

const useLanguagesListMock = useLanguagesList as jest.MockedFunction<typeof useLanguagesList>

const GEMINI: LanguageListTranscriptionServicesItem = {
  code: 'gemini',
  name: 'Gemini',
  priority: 20,
  action_id: ActionEnum.automatic_gemini_transcription,
}
const GOOGLE: LanguageListTranscriptionServicesItem = {
  code: 'goog',
  name: 'Google',
  priority: 10,
  action_id: ActionEnum.automatic_google_transcription,
}

function buildLanguage(code: string, services: LanguageListTranscriptionServicesItem[]): LanguageList {
  return {
    name: code,
    code,
    transcription_services: services,
    translation_services: [],
    url: `/api/v2/languages/${code}/`,
  }
}

function mockLanguagesList(result: Partial<ReturnType<typeof useLanguagesList>>) {
  useLanguagesListMock.mockReturnValue({ isLoading: false, isError: false, ...result } as ReturnType<
    typeof useLanguagesList
  >)
}

describe('pickTranscriptionService', () => {
  it('picks the first service of the language, in the order of the API', () => {
    const languages = [buildLanguage('fr', [GEMINI, GOOGLE])]

    chai.expect(pickTranscriptionService(languages, 'fr')).to.deep.equal({
      code: 'gemini',
      actionId: ActionEnum.automatic_gemini_transcription,
    })
    chai.expect(pickTranscriptionService([buildLanguage('fr', [GOOGLE, GEMINI])], 'fr')).to.deep.equal({
      code: 'goog',
      actionId: ActionEnum.automatic_google_transcription,
    })
  })

  it('skips a service that no automatic transcription action can call', () => {
    const noAction = { code: 'other', name: 'Other', priority: 30, action_id: null }
    const wrongAction = { code: 'mt', name: 'MT', priority: 25, action_id: ActionEnum.automatic_google_translation }
    const languages = [buildLanguage('fr', [noAction, wrongAction, GOOGLE])]

    chai.expect(pickTranscriptionService(languages, 'fr')?.code).to.equal('goog')
  })

  it('only looks at the language with the exact code', () => {
    const languages = [buildLanguage('fr-CA', [GEMINI]), buildLanguage('fr', [GOOGLE])]

    chai.expect(pickTranscriptionService(languages, 'fr')?.code).to.equal('goog')
    chai.expect(pickTranscriptionService(languages, 'f')).to.equal(undefined)
  })

  it('returns nothing for a language without a transcription service', () => {
    chai.expect(pickTranscriptionService([buildLanguage('fr', [])], 'fr')).to.equal(undefined)
    chai.expect(pickTranscriptionService([], 'fr')).to.equal(undefined)
  })
})

describe('useTranscriptionService', () => {
  beforeEach(() => {
    jest.clearAllMocks()
  })

  it('asks the API for the exact language code and returns its first service', () => {
    mockLanguagesList({
      data: { status: 200, data: { count: 1, results: [buildLanguage('fr', [GEMINI, GOOGLE])] } },
    } as Partial<ReturnType<typeof useLanguagesList>>)

    const { result } = renderHook(() => useTranscriptionService('fr'))

    const [params, options] = useLanguagesListMock.mock.calls[0]
    chai.expect(params).to.deep.equal({ q: 'code:fr' })
    chai.expect(options?.query?.enabled).to.equal(true)
    chai.expect(result.current.service).to.deep.equal({
      code: 'gemini',
      actionId: ActionEnum.automatic_gemini_transcription,
    })
  })

  it('does not call the API without a language', () => {
    mockLanguagesList({ data: undefined })

    const { result } = renderHook(() => useTranscriptionService(''))

    chai.expect(useLanguagesListMock.mock.calls[0][1]?.query?.enabled).to.equal(false)
    chai.expect(result.current.service).to.equal(undefined)
  })

  it('returns no service while loading or when the request failed', () => {
    mockLanguagesList({ data: undefined, isLoading: true })
    const loading = renderHook(() => useTranscriptionService('fr')).result.current
    chai.expect(loading.service).to.equal(undefined)
    chai.expect(loading.isLoading).to.equal(true)
    chai.expect(loading.isError).to.equal(false)

    mockLanguagesList({ data: { status: 401, data: { detail: 'nope' } }, isError: true } as Partial<
      ReturnType<typeof useLanguagesList>
    >)
    const failed = renderHook(() => useTranscriptionService('fr')).result.current
    chai.expect(failed.service).to.equal(undefined)
    chai.expect(failed.isError).to.equal(true)
  })
})
