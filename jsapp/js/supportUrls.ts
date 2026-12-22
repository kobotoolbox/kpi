import envStore from '#/envStore'

/** Paths relative to the configurable `support_url`, so self-hosted instances can point to their own docs. */
const SUPPORT_ARTICLE_PATHS = {
  accountUsageLimits: 'account_usage_limits.html',
  auditMetadata: 'form_meta.html#audit-metadata-question',
  backgroundAudioRecording: 'qualitative_data.html#recording-interviews-with-background-audio-recordings',
  cascadingSelect: 'cascading_select.html',
  dynamicDataAttachments: 'dynamic_data_attachment_formbuilder.html',
  editingDeletingData: 'editing_deleting_data.html',
  enableBackgroundAudio: 'form_meta.html#enabling-background-audio-recording',
  formMedia: 'upload_media.html',
  importCollection: 'import_collection.html',
  importXlsformViaUrl: 'xlsform_with_kobotoolbox.html#importing-an-xlsform-via-url',
  languageDashboard: 'language_dashboard.html',
  libraryLocking: 'library_locking.html',
  projectOwnershipTransfer: 'project_sharing_settings.html#transferring-ownership-of-a-project',
  restServices: 'rest_services.html',
  synchronousExports: 'connect_excel_powerbi.html',
  teamOwnershipTransfer: 'team_management_feature.html#transferring-ownership-of-your-team',
  transcriptionLanguages: 'transcription.html#supported-languages-for-transcription',
  translationLanguages: 'translation.html#supported-languages-for-translation',
  webformStyles: 'form_style.html',
} as const

export type SupportArticle = keyof typeof SUPPORT_ARTICLE_PATHS

/**
 * Returns the URL of a support article, or of the Help Center home page when no article is given.
 * Returns `undefined` when the instance has no `support_url` configured, so callers should hide the link.
 */
export function getSupportUrl(article?: SupportArticle): string | undefined {
  const baseUrl = envStore.data.support_url
  if (!baseUrl) {
    return undefined
  }
  return article ? baseUrl + SUPPORT_ARTICLE_PATHS[article] : baseUrl
}
