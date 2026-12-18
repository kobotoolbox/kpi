import { ActionEnum } from '#/api/models/actionEnum'
import type { AdvancedFeatureResponse } from '#/api/models/advancedFeatureResponse'
import type { DataResponse } from '#/api/models/dataResponse'
import type { DataSupplementResponse } from '#/api/models/dataSupplementResponse'
import type { SupplementalDataAutomaticTranscription } from '#/api/models/supplementalDataAutomaticTranscription'
import type { SupplementalDataAutomaticTranslation } from '#/api/models/supplementalDataAutomaticTranslation'
import type { SupplementalDataManualTranscription } from '#/api/models/supplementalDataManualTranscription'
import type { SupplementalDataManualTranslation } from '#/api/models/supplementalDataManualTranslation'
import type { SupplementalDataVersionItemAutomatic } from '#/api/models/supplementalDataVersionItemAutomatic'
import type { SupplementalDataVersionItemManual } from '#/api/models/supplementalDataVersionItemManual'

import type { LanguageCode, LocaleCode } from '#/components/languages/languagesStore'
import { ProcessingTab } from '#/components/processing/routes.utils'
import { findAttachmentByQuestionXpath } from '#/components/submissions/submissionMediaUtils'
import { QUESTION_TYPES } from '#/constants'
import type { AnyRowTypeName } from '#/constants'
import type { AssetResponse } from '#/dataInterface'
import { getLangAsObject } from '#/utils'
import type {
  DisplaysList,
  QualVersionItem,
  TranscriptVersionItem,
  TranslationVersionItem,
  TransxVersionItem,
} from './types'

/**
 * Type guard to check if a supplement version has a value property.
 *
 * @param supplementData - The supplement data to check
 * @returns True if the supplement data has a value property
 */
export function isSupplementVersionWithValue<
  T extends SupplementalDataVersionItemAutomatic | SupplementalDataVersionItemManual =
    | SupplementalDataVersionItemAutomatic
    | SupplementalDataVersionItemManual,
>(supplementData: T): supplementData is T & { _data: { value: string } } {
  return supplementData._data && 'value' in supplementData._data && typeof supplementData._data.value === 'string'
}

/**
 * Type guard to check if a supplement version is automatic (vs manual).
 *
 * @param SupplementVersion - The supplement version to check
 * @returns True if the supplement version is automatic
 */
export const isSupplementVersionAutomatic = (
  SupplementVersion: SupplementalDataVersionItemManual | SupplementalDataVersionItemAutomatic,
): SupplementVersion is SupplementalDataVersionItemAutomatic => {
  return 'status' in SupplementVersion._data
}

/** Every automatic transcription action ID the API knows (one per service, e.g. Google, Gemini). */
export type AutomaticTranscriptionAction = Extract<ActionEnum, `automatic_${string}_transcription`>

/**
 * Checks if given action ID belongs to an automatic transcription service, whichever one it is.
 */
export const isAutomaticTranscriptionAction = (actionId: string): actionId is AutomaticTranscriptionAction => {
  return /^automatic_.+_transcription$/.test(actionId)
}

/**
 * Sort function for TransxVersionItem objects by date created (newest first).
 *
 * @param a - First version item
 * @param b - Second version item
 * @returns Comparison result for sorting
 */
export const TransxVersionSortFunction = (a: TransxVersionItem, b: TransxVersionItem): number => {
  return a._dateCreated < b._dateCreated ? 1 : -1
}

/**
 * Returns all transcript versions (both manual and automatic) for given question
 */
export const getAllTranscriptVersions = (supplementData: DataSupplementResponse, xpath: string) => {
  return getAllTranscriptsFromSupplementData(supplementData, xpath).flatMap<TranscriptVersionItem>(
    (transcript) => transcript._versions,
  )
}

/**
 * Checks if given version item is a transcript
 */
export const isVersionItemTranscript = (
  supplementData: DataSupplementResponse,
  xpath: string,
  transxVersion: TransxVersionItem,
): boolean => {
  return getAllTranscriptVersions(supplementData, xpath).some((transcript) => transcript._uuid === transxVersion._uuid)
}

/**
 * Returns all translation versions (both manual and automatic) for given question for all languages (flat list)
 */
export const getAllTranslationVersions = (supplementData: DataSupplementResponse, xpath: string) => {
  const translations = [
    getManualTranslationsFromSupplementData(supplementData, xpath),
    ...getAutomaticTranslationsFromSupplementData(supplementData, xpath).map(([, value]) => value),
  ].filter(Boolean)

  const allTranslationVersions: TranslationVersionItem[] = []

  for (const translation of translations) {
    if (!translation) continue
    for (const value of Object.values(translation)) {
      if (value?._versions) {
        allTranslationVersions.push(...value._versions)
      }
    }
  }
  return allTranslationVersions
}

/**
 * Returns all translation versions (both manual and automatic) for given question for given language
 */
export const getAllTranslationVersionsForLanguage = (
  supplementData: DataSupplementResponse,
  xpath: string,
  languageCode: LanguageCode,
) => {
  return getAllTranslationVersions(supplementData, xpath).filter(
    (translation) => translation._data.language === languageCode,
  )
}

/**
 * Checks if given version item is a translation
 */
export const isVersionItemTranslation = (
  supplementData: DataSupplementResponse,
  xpath: string,
  transxVersion: TransxVersionItem,
): boolean => {
  const allTranslationVersions = getAllTranslationVersions(supplementData, xpath)
  return allTranslationVersions.some((translation) => translation._uuid === transxVersion._uuid)
}

// Transcriptions

/**
 * Retrieves manual transcription data for a specific field from supplement data.
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve transcription for
 * @returns The manual transcription object, or undefined if not found
 */
export const getManualTranscriptsFromSupplementData = (
  supplementData: DataSupplementResponse,
  xpath: string,
): SupplementalDataManualTranscription | undefined => {
  return supplementData[xpath]?.[ActionEnum.manual_transcription]
}

/**
 * Retrieves all automatic transcription data for a specific field from supplement data.
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve transcriptions for
 * @returns Array of tuples containing the key and transcription object
 */
export const getAutomaticTranscriptsFromSupplementData = (
  supplementData: DataSupplementResponse,
  xpath: string,
): Array<[AutomaticTranscriptionAction, SupplementalDataAutomaticTranscription]> => {
  return Object.entries(supplementData[xpath] || {}).filter(([key, _value]) =>
    isAutomaticTranscriptionAction(key),
  ) as Array<[AutomaticTranscriptionAction, SupplementalDataAutomaticTranscription]>
}

/**
 * Finds which automatic transcription service made given version. Accepting or deleting an automatic transcript has to
 * be sent to that same service's action.
 *
 * @returns The action ID, or undefined if the version is not an automatic transcript of this field
 */
export const getAutomaticTranscriptionActionForVersion = (
  supplementData: DataSupplementResponse,
  xpath: string,
  transcriptVersion: TranscriptVersionItem,
): AutomaticTranscriptionAction | undefined => {
  return getAutomaticTranscriptsFromSupplementData(supplementData, xpath).find(([, transcript]) =>
    transcript._versions.some((version) => version._uuid === transcriptVersion._uuid),
  )?.[0]
}

/**
 * Retrieves all transcriptions (manual and automatic) for a specific field from supplement data.
 * Including ones without values?
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve transcriptions for
 * @returns Array of all transcription objects
 */
export const getAllTranscriptsFromSupplementData = (
  supplementData: DataSupplementResponse,
  xpath: string,
): Array<SupplementalDataManualTranscription | SupplementalDataAutomaticTranscription> => {
  return [
    getManualTranscriptsFromSupplementData(supplementData, xpath),
    ...getAutomaticTranscriptsFromSupplementData(supplementData, xpath).map(([, value]) => value),
  ].filter((item): item is SupplementalDataManualTranscription | SupplementalDataAutomaticTranscription => !!item)
}

/**
 * Gets the most recent transcript version for a specific field.
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve transcript for
 * @returns The most recent transcript version, or undefined if none exist
 */
export const getLatestTranscriptVersionItem = (
  supplementData: DataSupplementResponse,
  xpath: string,
): TranscriptVersionItem | undefined => {
  return getAllTranscriptsFromSupplementData(supplementData, xpath)
    .flatMap<TranscriptVersionItem>((transcript) => transcript._versions)
    .sort(TransxVersionSortFunction)[0] as TranscriptVersionItem | undefined
}

/**
 * Language codes that must not be offered as translation targets, given the `language`/`locale` pair of the transcript
 * a translation would come from.
 *
 * Not just `[language]`, for two reasons. The back end translates from `locale` when it is set and never validates it
 * against `language`, so `{language: 'es', locale: 'fr-CA'}` is storable and would be translated from French. And
 * columns are keyed by base language (the back end does `language.split('-')[0]`), so `fr-CA` and `fr` end up sharing
 * one column. Both codes come back, which also covers a regional target if one ever reaches the dropdown.
 */
export const getBlockedTargetLanguages = (language: LanguageCode, locale?: LocaleCode | null): LanguageCode[] => {
  const source = locale || language
  return [...new Set([source, source.split('-')[0]])]
}

/**
 * Language codes a new translation must not target, based on the transcript it would be sourced from. Empty when there
 * is nothing to translate yet.
 *
 * Picks the source the way the back end does (`RequiresAdditionalSource.attach_action_dependency`): most recent
 * *acceptance* date, skipping versions that were never accepted. `getLatestTranscriptVersionItem` sorts by creation
 * date instead, and the two disagree when versions were accepted out of order, so don't swap one for the other.
 */
export const getTranslationSourceLanguages = (
  supplementData: DataSupplementResponse,
  xpath: string,
): LanguageCode[] => {
  const usableVersions = getAllTranscriptsFromSupplementData(supplementData, xpath)
    .flatMap<TranscriptVersionItem>((transcript) => transcript._versions)
    // An unaccepted version is not a source yet, and one with no text was deleted or never finished. `_dateAccepted` is
    // typed as a required string on manual versions but comes back empty, so check the value rather than the key.
    .filter((version) => Boolean(version._dateAccepted) && isSupplementVersionWithValue(version))

  // Newest acceptance first. These are ISO-8601 strings, so comparing them as strings gives chronological order.
  const latestAccepted = usableVersions.sort((a, b) => (a._dateAccepted! < b._dateAccepted! ? 1 : -1))[0]

  if (!latestAccepted) {
    return []
  }

  return getBlockedTargetLanguages(latestAccepted._data.language, latestAccepted._data.locale)
}

// Qual

/**
 * Gets the most recent qual version item for a specific field and question UUID,
 * combining both manual_qual and automatic_bedrock_qual versions.
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve qual for
 * @param questionUuid - The UUID of the qual question
 * @returns The most recent qual version item, or undefined if none exist
 */
export const getLatestQualVersionItem = (
  supplementData: DataSupplementResponse,
  xpath: string,
  questionUuid: string,
): QualVersionItem | undefined => {
  const manualVersions = supplementData[xpath]?.[ActionEnum.manual_qual]?.[questionUuid]?._versions ?? []
  const automaticVersions = supplementData[xpath]?.[ActionEnum.automatic_bedrock_qual]?.[questionUuid]?._versions ?? []
  const allVersions = [...manualVersions, ...automaticVersions] as QualVersionItem[]
  return allVersions.sort(TransxVersionSortFunction)[0]
}

// Translations

/**
 * Retrieves manual translation data for a specific field from supplement data.
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve translation for
 * @returns The manual translation object, or undefined if not found
 */
export const getManualTranslationsFromSupplementData = (
  supplementData: DataSupplementResponse,
  xpath: string,
): SupplementalDataManualTranslation | undefined => {
  return supplementData[xpath]?.[ActionEnum.manual_translation]
}

/**
 * Retrieves all automatic translation data for a specific field from supplement data.
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve translations for
 * @returns Array of tuples containing the key and translation object
 */
export const getAutomaticTranslationsFromSupplementData = (
  supplementData: DataSupplementResponse,
  xpath: string,
): Array<[string, SupplementalDataAutomaticTranslation]> => {
  return Object.entries(supplementData[xpath] || {}).filter(([key, _value]) =>
    key.match(/^automatic_.+_translation$/),
  ) as Array<[string, SupplementalDataAutomaticTranslation]>
}

/**
 * Gets the most recent translation version for a specific field and language.
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve translation for
 * @param languageCode
 * @returns The most recent translation version, or undefined if none exist
 */
export const getLatestAutomaticTranslationVersionItem = (
  supplementData: DataSupplementResponse,
  xpath: string,
  languageCode?: LanguageCode,
  includeWithoutValue = true,
): TranslationVersionItem | undefined => {
  const allTranslations = getAllTranslationsFromSupplementData(supplementData, xpath, includeWithoutValue)
  const filtered = allTranslations.filter((translation) => !languageCode || translation._data.language === languageCode)
  return filtered.sort(TransxVersionSortFunction)[0] as TranslationVersionItem | undefined
}

/**
 * Returns an array of the latest TranslationVersionItem for each language found in the supplement data.
 *
 * @param supplementData - The supplement data object
 * @param xpath - The field xpath to retrieve translations for
 * @param [includeWithoutValue] - Whether to return latest versions that are failed etc.
 * @returns Array of the most recent translation version for each language
 */
export const getAllTranslationsFromSupplementData = (
  supplementData: DataSupplementResponse,
  xpath: string,
  includeWithoutValue = true,
): TranslationVersionItem[] => {
  const translations = [
    getManualTranslationsFromSupplementData(supplementData, xpath),
    ...getAutomaticTranslationsFromSupplementData(supplementData, xpath).map(([, value]) => value),
  ].filter(Boolean)

  const allTranslationVersions: TranslationVersionItem[] = []
  const languageSet = new Set<LanguageCode>()

  for (const translation of translations) {
    if (!translation) continue

    for (const value of Object.values(translation)) {
      if (value?._versions) {
        allTranslationVersions.push(...value._versions)
        for (const version of value._versions) {
          languageSet.add(version._data.language)
        }
      }
    }
  }

  const latestVersions: TranslationVersionItem[] = []

  Array.from(languageSet).forEach((language) => {
    const versionsForLanguage = allTranslationVersions.filter((version) => version._data.language === language)
    const latestVersion = versionsForLanguage.sort(TransxVersionSortFunction)[0]
    if (latestVersion && (isSupplementVersionWithValue(latestVersion) || includeWithoutValue)) {
      latestVersions.push(latestVersion)
    }
  })

  return latestVersions
}

/**
 * The `source_language` property of a translation request. The back end requires it to translate a text response and
 * rejects it for any other question, so it's left out when there's no source language (i.e. for a transcript).
 */
export const getTranslationSourcePayload = (
  sourceLanguage: LanguageCode | null | undefined,
): { source_language?: LanguageCode } => (sourceLanguage ? { source_language: sourceLanguage } : {})

/**
 * The source language of the most recent translation that has one, i.e. one of a text response. The latest wins, so a
 * source corrected on a later translation replaces the earlier one.
 */
export const getSavedSourceLanguage = (
  translationVersions: Array<{ _dateCreated: string; _data: { source_language?: LanguageCode } }>,
): LanguageCode | undefined =>
  // These are ISO-8601 strings, so comparing them as strings gives chronological order
  [...translationVersions]
    .sort((a, b) => (a._dateCreated < b._dateCreated ? 1 : -1))
    .find((version) => version._data.source_language)?._data.source_language

/** The source language for a text response's translation when none was picked and the form's language is unknown. */
const DEFAULT_TEXT_SOURCE_LANGUAGE: LanguageCode = 'en'

/**
 * The code of the form's default language: the `default_language` setting, or else the first of the form's languages,
 * which is the default one. A text response is usually written in it, so it's a good first guess for its source
 * language. Only names with a code, e.g. "English (en)", can be mapped; a code with a region, e.g. "es-MX", gives its
 * base language. An unnamed default language gives nothing, rather than one of the form's other languages.
 */
export const getFormLanguageCode = (asset: AssetResponse): LanguageCode | undefined => {
  const formLanguage = asset.content?.settings?.default_language || asset.summary?.languages?.[0]
  return formLanguage ? getLangAsObject(formLanguage)?.code.split('-')[0] : undefined
}

/**
 * The source language to save an edit of a text response's translation with. The back end requires one, but
 * translations made before it was asked have none, so they get the best guess: the source of the response's other
 * translations, the form's language, or else English. A guess that is the translation's own language is skipped, since
 * the back end rejects it; `null` when every guess is.
 */
export const getEditSourceLanguage = (
  translationVersion: TranslationVersionItem,
  translationVersions: Parameters<typeof getSavedSourceLanguage>[0],
  asset: AssetResponse,
): LanguageCode | null => {
  const guesses = [
    translationVersion._data.source_language,
    getSavedSourceLanguage(translationVersions),
    getFormLanguageCode(asset),
    DEFAULT_TEXT_SOURCE_LANGUAGE,
  ]
  return guesses.find((code) => code && code !== translationVersion._data.language) ?? null
}

// Question type support

/** Whether a question type is an audio question (regular or background audio). */
export const isAudioQuestionType = (questionType: AnyRowTypeName | undefined): boolean =>
  questionType === QUESTION_TYPES.audio.id || questionType === QUESTION_TYPES['background-audio'].id

/** Whether a question type is a text question. */
export const isTextQuestionType = (questionType: AnyRowTypeName | undefined): boolean =>
  questionType === QUESTION_TYPES.text.id

/** Whether a question type is an image question. */
export const isImageQuestionType = (questionType: AnyRowTypeName | undefined): boolean =>
  questionType === QUESTION_TYPES.image.id

/** Whether a question type is one NLP processing supports (audio, text or image). */
export const isNlpSupported = (questionType: AnyRowTypeName | undefined): boolean =>
  isAudioQuestionType(questionType) || isTextQuestionType(questionType) || isImageQuestionType(questionType)

/** The label of an action that opens Processing for a question: images can only be analyzed. */
export const getProcessingActionLabel = (questionType: AnyRowTypeName | undefined): string => {
  if (isImageQuestionType(questionType)) {
    return t('Process image')
  } else if (isAudioQuestionType(questionType)) {
    return t('Process audio')
  }
  return t('Process text')
}

/**
 * Whether there is a source the automatic qualitative analysis can run on. Text
 * and image questions are analyzed straight from the submission (mirroring the
 * back end's `RequiresAdditionalSource.attach_action_dependency`): text needs a
 * non-empty answer, and image a photo that wasn't deleted (the answer keeps its
 * file name after a deletion). Every other type needs a transcript first.
 */
export const hasAnalysisSource = (
  questionType: AnyRowTypeName | undefined,
  submission: DataResponse,
  supplementData: DataSupplementResponse,
  xpath: string,
): boolean => {
  if (isImageQuestionType(questionType)) {
    const attachment = findAttachmentByQuestionXpath(submission, xpath)
    return attachment !== undefined && !attachment.is_deleted
  }
  if (isTextQuestionType(questionType)) {
    const answer = submission[xpath]
    return typeof answer === 'string' && answer.trim() !== ''
  }
  return getLatestTranscriptVersionItem(supplementData, xpath) !== undefined
}

// Displays

export enum StaticDisplays {
  // Keep the enum ordering, since it controls the order of display options in the UI
  Audio = 'Audio',
  Text = 'Text',
  Image = 'Image',
  Data = 'Data',
  Transcript = 'Transcript',
}

/** Displays showing the response itself, one per question type (see `isDisplayAvailable`). */
const ResponseDisplays = [StaticDisplays.Audio, StaticDisplays.Text, StaticDisplays.Image]

export const DefaultDisplays: Map<ProcessingTab, DisplaysList> = new Map([
  [ProcessingTab.Transcript, [...ResponseDisplays, StaticDisplays.Data]],
  [ProcessingTab.Translations, [...ResponseDisplays, StaticDisplays.Data, StaticDisplays.Transcript]],
  [ProcessingTab.Analysis, [...ResponseDisplays, StaticDisplays.Data, StaticDisplays.Transcript]],
])

/**
 * Whether a display applies to a question type. Audio, Text and Image show the response itself, so each one only
 * applies to its own question type.
 */
export function isDisplayAvailable(display: DisplaysList[number], questionType: AnyRowTypeName | undefined): boolean {
  if (display === StaticDisplays.Audio) return isAudioQuestionType(questionType)
  if (display === StaticDisplays.Text) return isTextQuestionType(questionType)
  if (display === StaticDisplays.Image) return isImageQuestionType(questionType)
  return true
}

/**
 * Returns the Processing tabs available for a given question type, in display
 * order, so the first one is the default tab. Transcript is omitted for
 * question types that have no audio/video response to transcribe (e.g. text),
 * and Translations too for those with no text to translate either (image).
 */
export function getAvailableTabsForQuestionType(questionType: AnyRowTypeName | undefined): ProcessingTab[] {
  if (isImageQuestionType(questionType)) {
    return [ProcessingTab.Analysis]
  }
  if (isTextQuestionType(questionType)) {
    return [ProcessingTab.Translations, ProcessingTab.Analysis]
  }
  return [ProcessingTab.Transcript, ProcessingTab.Translations, ProcessingTab.Analysis]
}

/**
 * Gets the default displays for a given processing tab, dropping whichever of Audio/Text/Image can't apply to the
 * given question type (they're mutually exclusive, and the baked-in defaults above include all of them).
 *
 * @param tabName - The processing tab name
 * @param questionType - The current question's type, if known
 * @returns Array of default displays for the tab, or empty array if undefined
 */
export const getDefaultDisplaysForTab = (
  tabName: ProcessingTab | undefined,
  questionType?: AnyRowTypeName,
): DisplaysList => {
  if (tabName === undefined) {
    return []
  }
  const defaults = DefaultDisplays.get(tabName) || []

  return defaults.filter((display) => isDisplayAvailable(display, questionType))
}

/**
 * Extracts language codes from an advanced features response and flattens the results
 */
export function getSuggestedLanguages(advancedFeaturesArray: AdvancedFeatureResponse[]): LanguageCode[] {
  const flattenedLanguages = advancedFeaturesArray.flatMap((advancedFeature) =>
    advancedFeature.params
      .filter((param): param is { language: string } => 'language' in param)
      .map((param) => param.language),
  )

  return [...new Set(flattenedLanguages)]
}
