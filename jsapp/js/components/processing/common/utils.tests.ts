import type { AdvancedFeatureResponse } from '#/api/models/advancedFeatureResponse'
import type { DataResponse } from '#/api/models/dataResponse'
import type { DataSupplementResponse } from '#/api/models/dataSupplementResponse'
import type { SupplementalDataManualTranscription } from '#/api/models/supplementalDataManualTranscription'
import type { SupplementalDataVersionItemManual } from '#/api/models/supplementalDataVersionItemManual'
import { submissionWithAttachmentsWithUnicode } from '#/components/submissions/submissionUtils.mocks'
import { QUESTION_TYPES } from '#/constants'
import type { AssetResponse } from '#/dataInterface'
import { ProcessingTab } from '../routes.utils'
import type { TranscriptVersionItem, TranslationVersionItem } from './types'
import {
  StaticDisplays,
  getAllTranscriptVersions,
  getAutomaticTranscriptionActionForVersion,
  getAvailableTabsForQuestionType,
  getBlockedTargetLanguages,
  getDefaultDisplaysForTab,
  getEditSourceLanguage,
  getFormLanguageCode,
  getSavedSourceLanguage,
  getSuggestedLanguages,
  getTranslationSourceLanguages,
  getTranslationSourcePayload,
  hasAnalysisSource,
  isAutomaticTranscriptionAction,
  isNlpSupported,
} from './utils'

// Mock AdvancedFeatureResponse objects for tests
const BASE: AdvancedFeatureResponse = {
  question_xpath: 'some_xpath',
  action: 'automatic_google_translation',
  uid: 'uid-1',
  params: [],
} as const

const EMPTY_PARAMS_RESPONSE: AdvancedFeatureResponse = {
  ...BASE,
  params: [],
}

const SINGLE_LANGUAGE_EN_RESPONSE: AdvancedFeatureResponse = {
  ...BASE,
  params: [{ language: 'en' }],
}

const MULTI_LANGUAGE_EN_FR_RESPONSE: AdvancedFeatureResponse = {
  ...BASE,
  params: [{ language: 'en' }, { language: 'fr' }],
}

const MULTI_LANGUAGE_FR_ES_RESPONSE: AdvancedFeatureResponse = {
  ...BASE,
  params: [{ language: 'fr' }, { language: 'es' }],
}

// Non-language param (e.g. ResponseAutomaticQualActionParams)
const NON_LANGUAGE_PARAM = { uuid: 'some-uuid' }

const PARAMS_WITHOUT_LANGUAGE_RESPONSE: AdvancedFeatureResponse = {
  ...BASE,
  params: [NON_LANGUAGE_PARAM, { language: 'de' }],
}

const PARAMS_EMPTY_OBJECT_RESPONSE: AdvancedFeatureResponse = {
  ...BASE,
  params: [NON_LANGUAGE_PARAM],
}

describe('getSuggestedLanguages', () => {
  it('returns an empty array for empty input', () => {
    chai.expect(getSuggestedLanguages([])).to.deep.equal([])
  })

  it('returns a single language from one AdvancedFeatureResponse', () => {
    chai.expect(getSuggestedLanguages([SINGLE_LANGUAGE_EN_RESPONSE])).to.deep.equal(['en'])
  })

  it('returns unique languages from multiple AdvancedFeatureResponse objects', () => {
    const input = [MULTI_LANGUAGE_EN_FR_RESPONSE, MULTI_LANGUAGE_FR_ES_RESPONSE]
    chai.expect(getSuggestedLanguages(input).sort()).to.deep.equal(['en', 'fr', 'es'].sort())
  })

  it('ignores params without a language property', () => {
    const input = [PARAMS_WITHOUT_LANGUAGE_RESPONSE, PARAMS_EMPTY_OBJECT_RESPONSE]
    chai.expect(getSuggestedLanguages(input)).to.deep.equal(['de'])
  })

  it('handles no params in AdvancedFeatureResponse', () => {
    chai.expect(getSuggestedLanguages([EMPTY_PARAMS_RESPONSE])).to.deep.equal([])
  })
})

const XPATH = 'audio_question'

/** Builds a transcript version. Pass `dateAccepted: ''` for a version still awaiting review. */
function buildTranscriptVersion(options: {
  uuid: string
  language: string
  dateCreated: string
  dateAccepted: string
  locale?: string
  value?: string | null
}): SupplementalDataVersionItemManual {
  return {
    _uuid: options.uuid,
    _dateCreated: options.dateCreated,
    _dateAccepted: options.dateAccepted,
    _data: {
      language: options.language,
      locale: options.locale,
      value: options.value === undefined ? 'Some transcribed text' : options.value,
    },
  }
}

/**
 * Wraps transcript versions in the `manual_transcription` shape of a supplement response. Pass no versions to get a
 * supplement with no transcription action at all, rather than one holding an empty `_versions` - the API requires at
 * least one entry there, so an empty list is a state that never occurs.
 */
function buildSupplement(versions: SupplementalDataVersionItemManual[]): DataSupplementResponse {
  const actions: Record<string, { manual_transcription: SupplementalDataManualTranscription }> = versions.length
    ? {
        [XPATH]: {
          manual_transcription: {
            _dateCreated: '2026-01-01T00:00:00Z',
            _dateModified: '2026-01-01T00:00:00Z',
            _versions: versions,
          },
        },
      }
    : {}

  // `DataSupplementResponse` is `{_version: string} & Record<string, SupplementalDataResponseAction>`, which asks
  // `_version` to be a string *and* an action object at the same time. No literal can satisfy that, hence the
  // assertion. Everything the tests read is typed above it, so a wrong transcription shape still fails to compile.
  return { _version: '1', ...actions } as DataSupplementResponse
}

describe('getBlockedTargetLanguages', () => {
  it('blocks just the language when there is no locale', () => {
    chai.expect(getBlockedTargetLanguages('en')).to.deep.equal(['en'])
  })

  it('blocks both a locale and its base language', () => {
    chai.expect(getBlockedTargetLanguages('en', 'en-CA')).to.deep.equal(['en-CA', 'en'])
  })

  it('blocks the locale over the language, since the back end translates from the locale', () => {
    // Nothing checks `locale` against `language`, so this mismatched pair can be stored and would be translated from
    // French. Blocking only `es` would leave `fr` pickable and bring the empty column back.
    chai.expect(getBlockedTargetLanguages('es', 'fr-CA')).to.deep.equal(['fr-CA', 'fr'])
  })

  it('treats an empty locale as absent', () => {
    chai.expect(getBlockedTargetLanguages('en', '')).to.deep.equal(['en'])
    chai.expect(getBlockedTargetLanguages('en', null)).to.deep.equal(['en'])
  })
})

describe('getTranslationSourceLanguages', () => {
  it('returns nothing when there are no transcripts at all', () => {
    chai.expect(getTranslationSourceLanguages(buildSupplement([]), XPATH)).to.deep.equal([])
  })

  it('returns the language of the only accepted transcript', () => {
    const supplement = buildSupplement([
      buildTranscriptVersion({
        uuid: 'v1',
        language: 'en',
        dateCreated: '2026-01-01T10:00:00Z',
        dateAccepted: '2026-01-01T11:00:00Z',
      }),
    ])
    chai.expect(getTranslationSourceLanguages(supplement, XPATH)).to.deep.equal(['en'])
  })

  it('ignores transcripts that were never accepted', () => {
    const supplement = buildSupplement([
      buildTranscriptVersion({
        uuid: 'v1',
        language: 'en',
        dateCreated: '2026-01-01T10:00:00Z',
        dateAccepted: '2026-01-01T11:00:00Z',
      }),
      // Newer, but still awaiting review, so the back end would not translate from it yet.
      buildTranscriptVersion({ uuid: 'v2', language: 'fr', dateCreated: '2026-01-02T10:00:00Z', dateAccepted: '' }),
    ])
    chai.expect(getTranslationSourceLanguages(supplement, XPATH)).to.deep.equal(['en'])
  })

  it('returns nothing when no transcript has been accepted', () => {
    const supplement = buildSupplement([
      buildTranscriptVersion({ uuid: 'v1', language: 'en', dateCreated: '2026-01-01T10:00:00Z', dateAccepted: '' }),
    ])
    chai.expect(getTranslationSourceLanguages(supplement, XPATH)).to.deep.equal([])
  })

  it('picks the most recently accepted transcript, not the most recently created one', () => {
    const supplement = buildSupplement([
      // Created first but accepted last, so this is the one the back end translates from.
      buildTranscriptVersion({
        uuid: 'v1',
        language: 'en',
        dateCreated: '2026-01-01T10:00:00Z',
        dateAccepted: '2026-01-03T10:00:00Z',
      }),
      buildTranscriptVersion({
        uuid: 'v2',
        language: 'fr',
        dateCreated: '2026-01-02T10:00:00Z',
        dateAccepted: '2026-01-02T11:00:00Z',
      }),
    ])
    chai.expect(getTranslationSourceLanguages(supplement, XPATH)).to.deep.equal(['en'])
  })

  it('ignores accepted transcripts that have no value left', () => {
    const supplement = buildSupplement([
      buildTranscriptVersion({
        uuid: 'v1',
        language: 'en',
        dateCreated: '2026-01-01T10:00:00Z',
        dateAccepted: '2026-01-01T11:00:00Z',
      }),
      // Deleted transcripts keep their acceptance date but lose the text.
      buildTranscriptVersion({
        uuid: 'v2',
        language: 'fr',
        dateCreated: '2026-01-02T10:00:00Z',
        dateAccepted: '2026-01-02T11:00:00Z',
        value: null,
      }),
    ])
    chai.expect(getTranslationSourceLanguages(supplement, XPATH)).to.deep.equal(['en'])
  })

  it("blocks the source transcript's locale and its base language", () => {
    const supplement = buildSupplement([
      buildTranscriptVersion({
        uuid: 'v1',
        language: 'en',
        locale: 'en-CA',
        dateCreated: '2026-01-01T10:00:00Z',
        dateAccepted: '2026-01-01T11:00:00Z',
      }),
    ])
    chai.expect(getTranslationSourceLanguages(supplement, XPATH)).to.deep.equal(['en-CA', 'en'])
  })

  it('blocks the locale even when it disagrees with the language', () => {
    const supplement = buildSupplement([
      buildTranscriptVersion({
        uuid: 'v1',
        language: 'es',
        locale: 'fr-CA',
        dateCreated: '2026-01-01T10:00:00Z',
        dateAccepted: '2026-01-01T11:00:00Z',
      }),
    ])
    chai.expect(getTranslationSourceLanguages(supplement, XPATH)).to.deep.equal(['fr-CA', 'fr'])
  })
})

describe('getTranslationSourcePayload', () => {
  it('is empty without a source language, as for a transcript', () => {
    chai.expect(getTranslationSourcePayload(null)).to.deep.equal({})
    chai.expect(getTranslationSourcePayload(undefined)).to.deep.equal({})
  })

  it('has the source language', () => {
    chai.expect(getTranslationSourcePayload('es')).to.deep.equal({ source_language: 'es' })
  })
})

describe('getSavedSourceLanguage', () => {
  it('returns nothing when no translation has a source language', () => {
    chai.expect(getSavedSourceLanguage([])).to.equal(undefined)
    chai.expect(getSavedSourceLanguage([{ _dateCreated: '2026-01-01T00:00:00Z', _data: {} }])).to.equal(undefined)
  })

  it('returns the source language of the most recent translation that has one', () => {
    chai
      .expect(
        getSavedSourceLanguage([
          { _dateCreated: '2026-01-01T00:00:00Z', _data: { source_language: 'en' } },
          { _dateCreated: '2026-01-03T00:00:00Z', _data: {} },
          { _dateCreated: '2026-01-02T00:00:00Z', _data: { source_language: 'es' } },
        ]),
      )
      .to.equal('es')
  })
})

describe('getEditSourceLanguage', () => {
  const asset = {
    content: { settings: { default_language: 'French (fr)' } },
    summary: { languages: ['French (fr)'] },
  } as unknown as AssetResponse
  const assetWithoutLanguage = { content: { settings: {} }, summary: { languages: [] } } as unknown as AssetResponse
  const buildVersion = (language: string, sourceLanguage?: string) =>
    ({
      _uuid: language,
      _dateCreated: '2026-01-01T00:00:00Z',
      _dateAccepted: '',
      _data: { language, value: 'text', ...(sourceLanguage ? { source_language: sourceLanguage } : {}) },
      _dependency: { _actionId: '', _uuid: '' },
    }) as unknown as TranslationVersionItem

  it("keeps the translation's own source language", () => {
    const version = buildVersion('de', 'es')
    chai.expect(getEditSourceLanguage(version, [version], asset)).to.equal('es')
  })

  it("falls back to the other translations' source language, then the form's language, then English", () => {
    const version = buildVersion('de')
    chai.expect(getEditSourceLanguage(version, [version, buildVersion('pt', 'es')], asset)).to.equal('es')
    chai.expect(getEditSourceLanguage(version, [version], asset)).to.equal('fr')
    chai.expect(getEditSourceLanguage(version, [version], assetWithoutLanguage)).to.equal('en')
  })

  it("skips a guess that is the translation's own language", () => {
    const version = buildVersion('fr')
    chai.expect(getEditSourceLanguage(version, [version], asset)).to.equal('en')
    chai.expect(getEditSourceLanguage(buildVersion('en'), [], assetWithoutLanguage)).to.equal(null)
  })
})

describe('getFormLanguageCode', () => {
  const buildAsset = (defaultLanguage: string | null, languages: Array<string | null>) =>
    ({
      content: { settings: { default_language: defaultLanguage } },
      summary: { languages },
    }) as unknown as AssetResponse

  it('prefers the default language setting', () => {
    chai.expect(getFormLanguageCode(buildAsset('Spanish (es)', ['English (en)', 'Spanish (es)']))).to.equal('es')
  })

  it('falls back to the first translation', () => {
    chai.expect(getFormLanguageCode(buildAsset(null, ['English (en)', 'Spanish (es)']))).to.equal('en')
  })

  it('gives the base language of a code with a region', () => {
    chai.expect(getFormLanguageCode(buildAsset('Español (es-MX)', []))).to.equal('es')
  })

  it('returns nothing when the form language is unknown or has no code', () => {
    chai.expect(getFormLanguageCode(buildAsset(null, []))).to.equal(undefined)
    chai.expect(getFormLanguageCode(buildAsset(null, [null]))).to.equal(undefined)
    // The responses are likely in the unnamed default language, not in the translation that has a name
    chai.expect(getFormLanguageCode(buildAsset(null, [null, 'French (fr)']))).to.equal(undefined)
    chai.expect(getFormLanguageCode(buildAsset('English', ['English']))).to.equal(undefined)
  })
})

describe('hasAnalysisSource', () => {
  const TRANSCRIPT = buildTranscriptVersion({
    uuid: 'v1',
    language: 'en',
    dateCreated: '2026-01-01T10:00:00Z',
    dateAccepted: '2026-01-01T11:00:00Z',
  })
  const TEXT = QUESTION_TYPES.text.id
  const AUDIO = QUESTION_TYPES.audio.id
  const IMAGE = QUESTION_TYPES.image.id

  /** Builds a submission whose answer at `XPATH` is the given value (omitted when `undefined`). */
  function buildSubmission(answer?: string): DataResponse {
    return (answer === undefined ? {} : { [XPATH]: answer }) as unknown as DataResponse
  }

  it('is true for a text question with an answer, even without a transcript', () => {
    chai.expect(hasAnalysisSource(TEXT, buildSubmission('hello'), buildSupplement([]), XPATH)).to.equal(true)
  })

  it('is false for a text question without an answer', () => {
    chai.expect(hasAnalysisSource(TEXT, buildSubmission(), buildSupplement([]), XPATH)).to.equal(false)
    chai.expect(hasAnalysisSource(TEXT, buildSubmission(''), buildSupplement([]), XPATH)).to.equal(false)
    chai.expect(hasAnalysisSource(TEXT, buildSubmission('   '), buildSupplement([]), XPATH)).to.equal(false)
  })

  const PHOTO_SUBMISSION = submissionWithAttachmentsWithUnicode as unknown as DataResponse
  const PHOTO_XPATH = submissionWithAttachmentsWithUnicode._attachments[0].question_xpath
  const DELETED_PHOTO_SUBMISSION = {
    ...submissionWithAttachmentsWithUnicode,
    _attachments: [{ ...submissionWithAttachmentsWithUnicode._attachments[0], is_deleted: true }],
  } as unknown as DataResponse

  it('is true for an image question with a photo, even without a transcript', () => {
    chai.expect(hasAnalysisSource(IMAGE, PHOTO_SUBMISSION, buildSupplement([]), PHOTO_XPATH)).to.equal(true)
  })

  it('is false for an image question whose photo was deleted', () => {
    chai.expect(hasAnalysisSource(IMAGE, DELETED_PHOTO_SUBMISSION, buildSupplement([]), PHOTO_XPATH)).to.equal(false)
  })

  it('is false for an image question without a photo', () => {
    chai.expect(hasAnalysisSource(IMAGE, buildSubmission(), buildSupplement([]), XPATH)).to.equal(false)
    // A file name alone isn't enough, the photo itself is what gets analyzed.
    chai.expect(hasAnalysisSource(IMAGE, buildSubmission('photo.jpg'), buildSupplement([]), XPATH)).to.equal(false)
  })

  it('is false for an audio question without a transcript', () => {
    chai.expect(hasAnalysisSource(AUDIO, buildSubmission(), buildSupplement([]), XPATH)).to.equal(false)
  })

  it('is true for an audio question with a transcript', () => {
    chai.expect(hasAnalysisSource(AUDIO, buildSubmission(), buildSupplement([TRANSCRIPT]), XPATH)).to.equal(true)
  })

  it('falls back to the transcript check when the question type is unknown', () => {
    chai.expect(hasAnalysisSource(undefined, buildSubmission(), buildSupplement([]), XPATH)).to.equal(false)
    chai.expect(hasAnalysisSource(undefined, buildSubmission(), buildSupplement([TRANSCRIPT]), XPATH)).to.equal(true)
  })
})

describe('isNlpSupported', () => {
  it('is true for audio, background audio, text and image questions', () => {
    chai.expect(isNlpSupported(QUESTION_TYPES.audio.id)).to.equal(true)
    chai.expect(isNlpSupported(QUESTION_TYPES['background-audio'].id)).to.equal(true)
    chai.expect(isNlpSupported(QUESTION_TYPES.text.id)).to.equal(true)
    chai.expect(isNlpSupported(QUESTION_TYPES.image.id)).to.equal(true)
  })

  it('is false for other question types and an unknown type', () => {
    chai.expect(isNlpSupported(QUESTION_TYPES.video.id)).to.equal(false)
    chai.expect(isNlpSupported(QUESTION_TYPES.file.id)).to.equal(false)
    chai.expect(isNlpSupported(QUESTION_TYPES.select_one.id)).to.equal(false)
    chai.expect(isNlpSupported(undefined)).to.equal(false)
  })
})

describe('getDefaultDisplaysForTab', () => {
  it('only keeps the response display of the question type', () => {
    chai
      .expect(getDefaultDisplaysForTab(ProcessingTab.Analysis, QUESTION_TYPES.audio.id))
      .to.deep.equal([StaticDisplays.Audio, StaticDisplays.Data, StaticDisplays.Transcript])
    chai
      .expect(getDefaultDisplaysForTab(ProcessingTab.Analysis, QUESTION_TYPES.text.id))
      .to.deep.equal([StaticDisplays.Text, StaticDisplays.Data, StaticDisplays.Transcript])
    chai
      .expect(getDefaultDisplaysForTab(ProcessingTab.Analysis, QUESTION_TYPES.image.id))
      .to.deep.equal([StaticDisplays.Image, StaticDisplays.Data, StaticDisplays.Transcript])
  })

  it('is empty without a tab', () => {
    chai.expect(getDefaultDisplaysForTab(undefined, QUESTION_TYPES.image.id)).to.deep.equal([])
  })
})

describe('getAvailableTabsForQuestionType', () => {
  it('has all three tabs for audio questions', () => {
    chai
      .expect(getAvailableTabsForQuestionType(QUESTION_TYPES.audio.id))
      .to.deep.equal([ProcessingTab.Transcript, ProcessingTab.Translations, ProcessingTab.Analysis])
  })

  it('has no Transcript for text questions', () => {
    chai
      .expect(getAvailableTabsForQuestionType(QUESTION_TYPES.text.id))
      .to.deep.equal([ProcessingTab.Translations, ProcessingTab.Analysis])
  })

  it('only has Analysis for image questions', () => {
    chai.expect(getAvailableTabsForQuestionType(QUESTION_TYPES.image.id)).to.deep.equal([ProcessingTab.Analysis])
  })
})

describe('automatic transcription services', () => {
  const XPATH = 'audio_question'

  function buildVersion(uuid: string) {
    return {
      _uuid: uuid,
      _dateCreated: '2026-01-01T00:00:00Z',
      _data: { language: 'en', value: 'hello', status: 'complete' },
    }
  }

  const supplement = {
    [XPATH]: {
      manual_transcription: { _versions: [buildVersion('manual-1')] },
      automatic_google_transcription: { _versions: [buildVersion('google-1')] },
      automatic_gemini_transcription: { _versions: [buildVersion('gemini-1')] },
      automatic_google_translation: { fr: { _versions: [buildVersion('translation-1')] } },
    },
  } as unknown as DataSupplementResponse

  describe('isAutomaticTranscriptionAction', () => {
    it('is true for every transcription service', () => {
      chai.expect(isAutomaticTranscriptionAction('automatic_google_transcription')).to.equal(true)
      chai.expect(isAutomaticTranscriptionAction('automatic_gemini_transcription')).to.equal(true)
    })

    it('is false for any other action', () => {
      chai.expect(isAutomaticTranscriptionAction('manual_transcription')).to.equal(false)
      chai.expect(isAutomaticTranscriptionAction('automatic_google_translation')).to.equal(false)
      chai.expect(isAutomaticTranscriptionAction('automatic_bedrock_qual')).to.equal(false)
    })
  })

  describe('getAllTranscriptVersions', () => {
    it('returns manual transcripts and the ones of every service', () => {
      const uuids = getAllTranscriptVersions(supplement, XPATH).map((version) => version._uuid)

      chai.expect(uuids).to.have.members(['manual-1', 'google-1', 'gemini-1'])
    })

    it('returns nothing for a question without supplement', () => {
      chai.expect(getAllTranscriptVersions(supplement, 'other_question')).to.deep.equal([])
    })
  })

  describe('getAutomaticTranscriptionActionForVersion', () => {
    function getAction(uuid: string) {
      return getAutomaticTranscriptionActionForVersion(supplement, XPATH, buildVersion(uuid) as TranscriptVersionItem)
    }

    it('returns the service that made the transcript', () => {
      chai.expect(getAction('google-1')).to.equal('automatic_google_transcription')
      chai.expect(getAction('gemini-1')).to.equal('automatic_gemini_transcription')
    })

    it('returns undefined for a manual transcript', () => {
      chai.expect(getAction('manual-1')).to.equal(undefined)
    })

    it('returns undefined for a version of another kind', () => {
      chai.expect(getAction('translation-1')).to.equal(undefined)
    })
  })
})
