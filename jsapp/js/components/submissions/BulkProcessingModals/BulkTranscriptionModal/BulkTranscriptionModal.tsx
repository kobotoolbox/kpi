import { Anchor, Checkbox, Group, Stack, Text } from '@mantine/core'
import { IconHelpCircleFilled } from '@tabler/icons-react'
import { useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ACCOUNT_ROUTES } from '#/account/routes.constants'
import type { ServerError } from '#/api/ServerError'
import type { BulkActionResponse } from '#/api/models/bulkActionResponse'
import {
  getAssetsAdvancedFeaturesBulkActionsListQueryKey,
  useAssetsAdvancedFeaturesBulkActionsCreate,
  useAssetsAdvancedFeaturesList,
} from '#/api/react-query/survey-data'
import {
  getOrganizationsServiceUsageRetrieveQueryKey,
  useOrganizationsServiceUsageRetrieve,
} from '#/api/react-query/user-team-organization-usage'
import Alert from '#/components/common/alert'
import RegionSelector from '#/components/languages/RegionSelector'
import { useTranscriptionService } from '#/components/languages/useTranscriptionService'
import { getSuggestedLanguages } from '#/components/processing/common/utils'
import { getSupplementalPathParts } from '#/components/processing/processingUtils'
import { hasTranscriptInAnyLanguage } from '#/components/submissions/bulkProcessingUtils'
import { useCalculateAudioDuration } from '#/components/submissions/useCalculateAudioDuration.hook'
import type { SubmissionResponse } from '#/dataInterface'
import { useProfile } from '#/stores/useProfile'
import { getSupportUrl } from '#/supportUrls'
import { formatTimeFromSeconds, getSubmissionRootUuid, notify } from '#/utils'
import ActionIcon from '../../../common/ActionIcon'
import ButtonNew from '../../../common/ButtonNew'
import LanguageSelector from '../../../languages/LanguageSelector'
import type { LanguageCode } from '../../../languages/languagesStore'
import { BulkProcessingWarningModal } from '../../BulkProcessingModals/BulkProcessingWarningModal'
import BulkProcessingAlerts from '../alerts/BulkProcessingAlerts'
import { useBulkProcessingAlerts } from '../alerts/useBulkProcessingAlerts'

function getAlreadyTranscribedMessage(count: number, duration: string): string {
  return (
    count === 1
      ? t('1 audio file totaling ##duration## already transcribed and will be ignored')
      : t('##count## audio files totaling ##duration## already transcribed and will be ignored')
  )
    .replace('##count##', String(count))
    .replace('##duration##', duration)
}

export interface BulkTranscriptionModalProps {
  fieldXpath: string
  assetUid: string
  selectedSubmissions: SubmissionResponse[]
  selectedRowsCount: number
  showWarningModal: boolean
  activeBulkActions: BulkActionResponse[]
  onRequestClose: () => void
  onSuccess: () => void
}

export function BulkTranscriptionModal(props: BulkTranscriptionModalProps) {
  const [showWarningModal, setShowWarningModal] = useState<boolean>(props.showWarningModal)
  const [selectedLanguage, setSelectedLanguage] = useState<LanguageCode | null>(null)
  const [selectedRegion, setSelectedRegion] = useState<LanguageCode | null>(null)
  const [autoAccept, setAutoAccept] = useState(false)
  const queryClient = useQueryClient()

  const { mutate: createBulkTranscription, isPending } = useAssetsAdvancedFeaturesBulkActionsCreate({
    mutation: {
      onSuccess: () => {
        notify.success(t('Bulk transcription request submitted successfully'))

        // Invalidate the bulk actions list so React Query refetches it.
        // This triggers BulkProcessingBanner to appear (or update its count if already visible).
        queryClient.invalidateQueries({
          queryKey: getAssetsAdvancedFeaturesBulkActionsListQueryKey(props.assetUid),
        })

        props.onRequestClose()
        props.onSuccess()
      },
      onError: (error) => {
        // This custom error handler overrides the default onErrorDefaultHandler,
        // preventing the generic "400 Bad Request" notification from showing.
        // Extract the specific error message from the parsed response
        const serverError = error as ServerError
        const errorResponse = serverError.parsedResponse as {
          submission_uuids?: string[]
        }

        // Use the submission_uuids error message if available, otherwise show a generic fallback
        const errorMessage =
          errorResponse?.submission_uuids?.join(', ') || t('Failed to start transcription. Please try again.')

        notify.error(errorMessage)
      },
    },
  })
  // The service (and so the action) depends on the selected language
  const {
    service,
    isLoading: isLoadingService,
    isError: isErrorService,
    refetch: refetchService,
  } = useTranscriptionService(selectedLanguage ?? '')
  // The languages were loaded, and none of the services can transcribe the selected one
  const isLanguageUnsupported = !!selectedLanguage && !service && !isLoadingService && !isErrorService

  // Get organization ID to check ASR limits
  const profile = useProfile()
  const organizationId = profile.isPending ? undefined : profile.currentLoggedAccount?.organization?.uid
  const { data, isLoading: isLoadingUsage } = useOrganizationsServiceUsageRetrieve(organizationId!, {
    query: {
      queryKey: getOrganizationsServiceUsageRetrieveQueryKey(organizationId!),
      enabled: !!organizationId,
    },
  })
  const serviceUsageData = data?.status === 200 ? data.data : null
  const userAsrBalance = serviceUsageData?.balances?.asr_seconds ?? null
  const hasExceededLimit = userAsrBalance?.exceeded ?? false

  // Fetch advanced features to get suggested languages
  const { data: advancedFeaturesData } = useAssetsAdvancedFeaturesList(props.assetUid)
  const advancedFeatures = advancedFeaturesData?.status === 200 ? advancedFeaturesData.data : []
  const suggestedLanguages = getSuggestedLanguages(advancedFeatures)

  const { sourceRowPath } = getSupplementalPathParts(props.fieldXpath)

  // Keep the quota estimate aligned with the rows that will actually be sent.
  // The alert hook filters already-transcribed submissions later, so we mirror
  // that exclusion here instead of counting every selected row up front.
  const transcribableSubmissions = useMemo(
    () => props.selectedSubmissions.filter((submission) => !hasTranscriptInAnyLanguage(submission, props.fieldXpath)),
    [props.selectedSubmissions, props.fieldXpath],
  )

  const {
    duration: totalSelectedAudioDuration,
    isLoading: isTotalSelectedAudioDurationLoading,
    isError: isTotalSelectedAudioDurationError,
  } = useCalculateAudioDuration({
    selectedSubmissions: transcribableSubmissions,
    fieldId: sourceRowPath,
    assetUid: props.assetUid,
  })

  const requiredSeconds =
    isTotalSelectedAudioDurationLoading || isTotalSelectedAudioDurationError ? undefined : totalSelectedAudioDuration

  const { activeAlerts, hasErrors, hasBlockingError, eligibleSubmissions, eligibleSubmissionUuids } =
    useBulkProcessingAlerts({
      actionType: 'transcript',
      selectedSubmissions: props.selectedSubmissions,
      selectedLanguage: selectedLanguage || undefined,
      selectedRegion: selectedRegion || undefined,
      fieldXpath: props.fieldXpath,
      requiredAmount: requiredSeconds,
      serviceUsageData: serviceUsageData || undefined,
      activeBulkActions: props.activeBulkActions,
    })

  const alreadyTranscribedSubmissionUuids = useMemo(
    () => activeAlerts.find((alert) => alert.id === 'already-transcribed')?.filteredSubmissionUuids ?? [],
    [activeAlerts],
  )

  const alreadyTranscribedSubmissions = useMemo(() => {
    if (alreadyTranscribedSubmissionUuids.length === 0) {
      return []
    }
    const uuids = new Set(alreadyTranscribedSubmissionUuids)
    return props.selectedSubmissions.filter((submission) => uuids.has(getSubmissionRootUuid(submission)))
  }, [alreadyTranscribedSubmissionUuids, props.selectedSubmissions])

  const {
    duration: audioDuration,
    isLoading: isAudioDurationLoading,
    isError: isAudioDurationError,
    // TODO: For DEV-1399, we probably will want to incorporate an error message to the user telling them that we
    // couldn't calculate their ASR time remaining.
    errorMessage: audioDurationErrorMesssage,
  } = useCalculateAudioDuration({
    selectedSubmissions: eligibleSubmissions,
    fieldId: sourceRowPath,
    assetUid: props.assetUid,
  })

  const {
    duration: alreadyTranscribedDuration,
    isLoading: isAlreadyTranscribedDurationLoading,
    isError: isAlreadyTranscribedDurationError,
  } = useCalculateAudioDuration({
    selectedSubmissions: alreadyTranscribedSubmissions,
    fieldId: sourceRowPath,
    assetUid: props.assetUid,
  })

  // Keep useBulkProcessingAlerts generic, then enrich just the transcription-specific
  // "already transcribed" warning with duration text calculated in this modal.
  // All other alerts are rendered exactly as returned by the hook.
  const activeAlertsWithResolvedMinutes = useMemo(() => {
    const duration =
      isAlreadyTranscribedDurationLoading || isAlreadyTranscribedDurationError
        ? '…'
        : formatTimeFromSeconds(alreadyTranscribedDuration)

    return activeAlerts.map((alert) => {
      if (alert.id !== 'already-transcribed') {
        return alert
      }

      const computedValues = {
        ...alert.computedValues,
        duration,
      }

      return {
        ...alert,
        computedValues,
        message: getAlreadyTranscribedMessage(
          Number(alert.computedValues.count ?? 0),
          String(computedValues.duration ?? 0),
        ),
      }
    })
  }, [activeAlerts, alreadyTranscribedDuration, isAlreadyTranscribedDurationError, isAlreadyTranscribedDurationLoading])

  const handleLanguageChange = (language: LanguageCode | null) => {
    setSelectedLanguage(language)
    setSelectedRegion(null)
  }

  const handleRegionChange = (region: LanguageCode | null) => {
    setSelectedRegion(region)
  }

  const handleStartTranscription = () => {
    if (!service) {
      return
    }

    // Use eligibleSubmissionUuids from the alerts hook to filter out submissions
    // that have been flagged by warning evaluators (e.g., already transcribed, no source)
    createBulkTranscription({
      uidAsset: props.assetUid,
      data: {
        action_id: service.actionId,
        question_xpath: sourceRowPath,
        submission_uuids: eligibleSubmissionUuids,
        auto_accept: autoAccept,
        params: {
          language: selectedLanguage!,
          locale: selectedRegion || undefined,
        },
      },
    })
  }

  const handleWarningContinue = () => {
    setShowWarningModal(!showWarningModal)
  }

  return (
    <>
      {showWarningModal && (
        <BulkProcessingWarningModal
          selectedRowsCount={props.selectedRowsCount}
          onRequestClose={props.onRequestClose}
          handleWarningContinue={handleWarningContinue}
        />
      )}

      {!showWarningModal && (
        <Stack gap='md'>
          {isAudioDurationError && audioDurationErrorMesssage && (
            <Alert type='warning' iconName='information'>
              {audioDurationErrorMesssage}
            </Alert>
          )}

          <Text size='sm'>
            {t(
              'Your ##total_files## audio files are a total of ##total_length##. This may take longer to complete than the total duration of your files.',
            )
              .replace('##total_files##', String(eligibleSubmissions.length))
              .replace(
                '##total_length##',
                isAudioDurationLoading || isAudioDurationError ? '…' : formatTimeFromSeconds(audioDuration),
              )}
          </Text>

          <Group gap='sm' align='flex-start' wrap='nowrap' grow>
            <LanguageSelector
              disabled={hasExceededLimit || isLoadingUsage || hasBlockingError}
              onLanguageChange={handleLanguageChange}
              value={selectedLanguage}
              required
              suggestedLanguages={suggestedLanguages}
              serviceType='transcript'
              highlightAutomatic
              // Smaller message to fit in the modal
              nothingFoundMessage={t('I cannot find my language')}
            />
            <RegionSelector
              disabled={!selectedLanguage || hasExceededLimit || isLoadingUsage || hasBlockingError}
              rootLanguage={selectedLanguage || ''}
              serviceCode={service?.code ?? ''}
              serviceType='transcription'
              onRegionChange={handleRegionChange}
              titleOverride={t('Select a region')}
            />
          </Group>

          <Group gap='xs'>
            <Checkbox
              checked={autoAccept}
              onChange={(event) => setAutoAccept(event.currentTarget.checked)}
              label={t('Automatically approve resulting transcriptions')}
            />
            <ActionIcon
              size='sm'
              variant='transparent'
              c='gray.5'
              icon={IconHelpCircleFilled}
              aria-label={t('About automatic approval')}
              tooltip={t('All generated transcripts will be approved automatically without requiring manual review')}
              style={{ cursor: 'default' }}
            />
          </Group>

          <BulkProcessingAlerts activeAlerts={activeAlertsWithResolvedMinutes} />

          {isErrorService && (
            <Alert type='error' iconName='alert'>
              <Group gap='xs'>
                {t('Failed to load the transcription service for this language.')}
                <ButtonNew size='sm' variant='light' onClick={() => refetchService()}>
                  {t('Retry')}
                </ButtonNew>
              </Group>
            </Alert>
          )}

          {isLanguageUnsupported && (
            <Alert type='warning' iconName='information'>
              {t('Automatic transcription is not available for this language. Please select another one.')}
            </Alert>
          )}

          <Text size='xs'>
            {t('Automatic transcription is provided by Google Cloud Platform.')}
            {getSupportUrl('transcriptionLanguages') && (
              <>
                &nbsp;
                <Anchor href={getSupportUrl('transcriptionLanguages')} underline='always'>
                  {t('Learn more')}
                </Anchor>
              </>
            )}
          </Text>

          <Group justify='flex-end' mt='md'>
            <ButtonNew onClick={props.onRequestClose} variant='light'>
              {t('Cancel')}
            </ButtonNew>
            {!hasExceededLimit && (
              <ButtonNew
                loading={isPending}
                onClick={handleStartTranscription}
                disabled={!selectedLanguage || !service || isLoadingUsage || hasErrors}
              >
                {t('Start transcription')}
              </ButtonNew>
            )}
            {hasExceededLimit && (
              <ButtonNew
                loading={isLoadingUsage}
                type='button'
                variant='light'
                component={Link}
                to={ACCOUNT_ROUTES.ADD_ONS}
                onClick={props.onRequestClose}
              >
                {t('Purchase add-on')}
              </ButtonNew>
            )}
          </Group>
        </Stack>
      )}
    </>
  )
}
