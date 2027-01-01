import { Group, Stack, Text } from '@mantine/core'
import { useQueryClient } from '@tanstack/react-query'
import { groupBy } from 'lodash-es'
import { useState } from 'react'
import { actions } from '#/actions'
import type { ServerError } from '#/api/ServerError'
import { ActionIdEnum } from '#/api/models/actionIdEnum'
import type { BulkAcceptRequest } from '#/api/models/bulkAcceptRequest'
import { OperationEnum } from '#/api/models/operationEnum'
import {
  getAssetsAdvancedFeaturesBulkActionsListQueryKey,
  useAssetsDataSupplementsBulkCreate,
} from '#/api/react-query/survey-data'
import ButtonNew from '#/components/common/ButtonNew'
import Alert from '#/components/common/alert'
import type { AutomaticTranscriptionAction } from '#/components/processing/common/utils'
import { getSupplementalPathParts } from '#/components/processing/processingUtils'
import { BulkProcessingWarningModal } from '#/components/submissions/BulkProcessingModals/BulkProcessingWarningModal'
import type { SubmissionResponse } from '#/dataInterface'
import { getSubmissionRootUuid, notify } from '#/utils'
import BulkProcessingAlerts from '../alerts/BulkProcessingAlerts'
import { useBulkProcessingAlerts } from '../alerts/useBulkProcessingAlerts'

export interface BulkApproveModalProps {
  fieldXpath: string
  assetUid: string
  selectedRowsCount: number
  showWarningModal: boolean
  onRequestClose: () => void
  onSuccess: () => void
  selectedSubmissions: SubmissionResponse[]
}

/**
 * Builds the requests that approve given submissions in given column.
 *
 * A request approves the results of a single action. Transcripts can come from different ones (e.g. Google, Gemini), so
 * they get one request per action.
 */
function getApproveRequests(fieldXpath: string, submissions: SubmissionResponse[]): BulkAcceptRequest[] {
  // e.g., "_supplementalDetails/q1/transcript_en" -> "q1"
  // or "_supplementalDetails/q1/translation_fr" -> "q1"
  const { sourceRowPath, type, languageCode } = getSupplementalPathParts(fieldXpath)

  if (type === 'translation') {
    return [
      {
        submission_uids: submissions.map(getSubmissionRootUuid),
        question_xpath: sourceRowPath,
        action_id: ActionIdEnum.automatic_google_translation,
        language: languageCode,
        operation: OperationEnum.accept,
      },
    ]
  }

  const submissionsByAction = groupBy(
    submissions,
    (submission) => submission._supplementalDetails?.[sourceRowPath]?.transcript?.actionId,
  )
  return Object.entries(submissionsByAction).map(([actionId, actionSubmissions]) => ({
    submission_uids: actionSubmissions.map(getSubmissionRootUuid),
    question_xpath: sourceRowPath,
    action_id: actionId as AutomaticTranscriptionAction,
    operation: OperationEnum.accept,
  }))
}

export function BulkApproveModal(props: BulkApproveModalProps) {
  const [showWarningModal, setShowWarningModal] = useState<boolean>(props.showWarningModal)
  const [isApproving, setIsApproving] = useState(false)
  const [submissionsToApprove, setSubmissionsToApprove] = useState(props.selectedSubmissions)
  const queryClient = useQueryClient()

  const isTranslationColumn = getSupplementalPathParts(props.fieldXpath).type === 'translation'

  // Both the count we show and the uuids we send come from here, so the modal can't
  // promise to approve more submissions than it actually will.
  const { activeAlerts, eligibleSubmissions, hasErrors } = useBulkProcessingAlerts({
    actionType: 'approve',
    selectedSubmissions: submissionsToApprove,
    fieldXpath: props.fieldXpath,
  })

  const { mutateAsync: bulkApprove } = useAssetsDataSupplementsBulkCreate({
    mutation: {
      onError: (error) => {
        // This custom error handler overrides the default onErrorDefaultHandler,
        // preventing the generic "400 Bad Request" notification from showing.
        // Extract the specific error message from the parsed response
        const serverError = error as ServerError

        const errorResponse = serverError.parsedResponse as {
          submission_uids?: string[]
        }

        // Use the submission_uids error message if available, otherwise show a generic fallback
        const errorMessage =
          errorResponse?.submission_uids?.join(', ') || t('Failed to approve submissions. Please try again.')

        notify.error(errorMessage)
      },
    },
  })

  const handleApproveSubmissions = async () => {
    setIsApproving(true)
    const requests = getApproveRequests(props.fieldXpath, eligibleSubmissions)
    const results = await Promise.allSettled(requests.map((data) => bulkApprove({ uidAsset: props.assetUid, data })))
    setIsApproving(false)

    // `onError` above already told the user about the failed requests.
    const responses = results.filter((result) => result.status === 'fulfilled').map((result) => result.value)
    if (responses.length === 0) {
      return
    }
    const failedUids = requests
      .filter((_request, index) => results[index].status === 'rejected')
      .flatMap((request) => request.submission_uids)

    const acceptedCount = responses.reduce(
      (total, response) => total + (response.status === 200 ? response.data.accepted_count : 0),
      0,
    )
    if (acceptedCount > 0) {
      notify.success(t('Successfully approved ##count## submission(s)').replace('##count##', String(acceptedCount)))
    } else if (failedUids.length === 0) {
      // We only send submissions that need approval, so if we end up here they
      // got approved somewhere else while this modal was open.
      notify.warning(t('No submissions were approved. They have been approved already.'))
    }

    // Invalidate the bulk actions list so React Query refetches it.
    queryClient.invalidateQueries({
      queryKey: getAssetsAdvancedFeaturesBulkActionsListQueryKey(props.assetUid),
    })

    // Trigger table refresh to show updated acceptance status
    actions.resources.refreshTableSubmissions()

    if (failedUids.length > 0) {
      // Stay open with only the submissions that still need approval, so the user can try again.
      setSubmissionsToApprove(
        eligibleSubmissions.filter((submission) => failedUids.includes(getSubmissionRootUuid(submission))),
      )
      return
    }

    props.onRequestClose()
    props.onSuccess()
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
          <Alert type='info' iconName='information'>
            <Text>
              {isTranslationColumn &&
                t(
                  'The selected translations were automatically generated and should be reviewed to ensure accuracy. Once approved, they will be saved and displayed in your data table.',
                )}
              {!isTranslationColumn &&
                t(
                  'The selected transcripts were automatically generated and should be reviewed to ensure accuracy. Once approved, they will be saved and displayed in your data table.',
                )}
            </Text>
          </Alert>

          {/*
            On purpose we don't say "selected" here, because this number only counts
            the rows that need approval, which can be fewer than what was selected.
          */}
          <Text>
            {isTranslationColumn &&
              (eligibleSubmissions.length === 1
                ? t('Do you want to approve 1 translation?')
                : t('Do you want to approve ##count## translations?').replace(
                    '##count##',
                    String(eligibleSubmissions.length),
                  ))}
            {!isTranslationColumn &&
              (eligibleSubmissions.length === 1
                ? t('Do you want to approve 1 transcript?')
                : t('Do you want to approve ##count## transcripts?').replace(
                    '##count##',
                    String(eligibleSubmissions.length),
                  ))}
          </Text>

          <BulkProcessingAlerts activeAlerts={activeAlerts} />

          <Group justify='flex-end' mt='md'>
            <ButtonNew onClick={props.onRequestClose} variant='light' disabled={isApproving}>
              {t('Cancel')}
            </ButtonNew>
            <ButtonNew loading={isApproving} onClick={handleApproveSubmissions} disabled={hasErrors}>
              {t('Approve')}
            </ButtonNew>
          </Group>
        </Stack>
      )}
    </>
  )
}
