import { useMemo } from 'react'
import type { LanguageList } from '#/api/models/languageList'
import type { LanguagesListParams } from '#/api/models/languagesListParams'
import { getLanguagesListQueryKey, useLanguagesList } from '#/api/react-query/other'
import { type AutomaticTranscriptionAction, isAutomaticTranscriptionAction } from '#/components/processing/common/utils'
import type { LanguageCode, TransxServiceCode } from './languagesStore'

export interface TranscriptionServiceChoice {
  /** Service code, e.g. `goog`. Regions of a language are listed per service code. */
  code: TransxServiceCode
  /** The action that calls this service. */
  actionId: AutomaticTranscriptionAction
}

/**
 * Picks the service that transcribes given language. The API lists the services of a language by priority, so this is
 * the first one that an automatic transcription action can call.
 */
export const pickTranscriptionService = (
  languages: readonly LanguageList[],
  languageCode: LanguageCode,
): TranscriptionServiceChoice | undefined => {
  const language = languages.find((item) => item.code === languageCode)
  for (const service of language?.transcription_services ?? []) {
    if (service.code && service.action_id && isAutomaticTranscriptionAction(service.action_id)) {
      return { code: service.code, actionId: service.action_id }
    }
  }
  return undefined
}

/**
 * Tells which service (and so which action) transcribes given language.
 */
export const useTranscriptionService = (languageCode: LanguageCode) => {
  // Exact match on the code. The language detail endpoint doesn't tell the action of a service, the list does.
  const params: LanguagesListParams = { q: `code:${languageCode}` }
  const { data, isLoading, isError, refetch } = useLanguagesList(params, {
    query: {
      queryKey: getLanguagesListQueryKey(params),
      enabled: languageCode !== '',
    },
  })
  const languages = data?.status === 200 ? data.data.results : undefined

  const service = useMemo(
    () => (languages ? pickTranscriptionService(languages, languageCode) : undefined),
    [languages, languageCode],
  )

  return { service, isLoading, isError, refetch }
}
