import type { _DataResponseAttachmentsItem } from '#/api/models/_dataResponseAttachmentsItem'
import type { DataResponse } from '#/api/models/dataResponse'
import type { DataSupplementResponse } from '#/api/models/dataSupplementResponse'
import { getLatestTranscriptVersionItem } from '#/components/processing/common/utils'
import { getMediaAttachment } from '#/components/submissions/submissionUtils'
import type { SubmissionAttachment } from '#/dataInterface'
import { getEstimatedTranscriptionDurationSeconds } from '#/utils'
import { MAX_AUTOMATIC_TRANSCRIPTION_AUDIO_MINUTES } from '../../common/constants'

/**
 * Returns an error string or the attachment. It's basically a wrapper function
 * over `getMediaAttachment` for DRY purposes.
 */
export function getAttachmentForProcessing(
  questionXPath: string,
  submissionData?: DataResponse,
): string | SubmissionAttachment {
  const errorMessage = 'Insufficient data'
  const fileName = submissionData?._attachments?.find(
    (attachment: _DataResponseAttachmentsItem) => attachment.question_xpath === questionXPath,
  )?.filename
  if (!fileName) {
    return errorMessage
  }

  return getMediaAttachment(submissionData, fileName, questionXPath)
}

/**
 * Whether an audio of this length is past what the automatic transcription can handle.
 *
 * A `0` - not measured yet, or the backend couldn't tell - is not too long: better to let a job run
 * and fail than to block a file that would have worked.
 */
export const isAudioTooLongForAutomaticTranscription = (durationSeconds: number): boolean =>
  durationSeconds > MAX_AUTOMATIC_TRANSCRIPTION_AUDIO_MINUTES * 60

/**
 * For given length of an audio file (in seconds) returns a human-friendly
 * rough estimate of how long would it take to transcribe it.
 */
export function secondsToTranscriptionEstimate(sourceSeconds: number): string {
  // Rounded up, so the wording never promises less than the estimate.
  const minutes = Math.ceil(getEstimatedTranscriptionDurationSeconds(sourceSeconds) / 60)
  if (minutes <= 1) {
    return t('about a minute')
  }
  return t('about ##number## minutes').replace('##number##', String(minutes))
}

interface TranscriptionProgress {
  /** 0–99. Never 100, which would read as done. */
  percent: number
  /** Past the estimate. Show a message instead of a percentage stuck at 99%. */
  isOverdue: boolean
}

/**
 * Progress of the latest automatic transcript, counted from its version's `_dateCreated` to `nowMs`. The start comes
 * from the backend, so a page reload doesn't reset it. The clock is the browser's, so a stalled worker still ends up
 * overdue.
 */
export function getTranscriptionProgress(
  supplement: DataSupplementResponse,
  questionXpath: string,
  sourceSeconds: number,
  nowMs: number,
): TranscriptionProgress | undefined {
  const latestVersion = getLatestTranscriptVersionItem(supplement, questionXpath)
  // Not the action's `_dateCreated`, which dates its first ever version.
  const elapsedSeconds = (nowMs - Date.parse(latestVersion?._dateCreated ?? '')) / 1000
  if (!Number.isFinite(elapsedSeconds)) {
    return undefined
  }

  const estimateSeconds = getEstimatedTranscriptionDurationSeconds(sourceSeconds)
  return {
    percent: Math.max(0, Math.min(99, Math.floor((elapsedSeconds / estimateSeconds) * 100))),
    isOverdue: elapsedSeconds > estimateSeconds,
  }
}
