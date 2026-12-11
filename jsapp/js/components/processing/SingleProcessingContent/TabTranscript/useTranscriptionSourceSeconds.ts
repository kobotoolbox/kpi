import { useMemo } from 'react'
import type { DataResponse } from '#/api/models/dataResponse'
import { useAudioDurations } from '#/components/submissions/useCalculateAudioDuration.hook'
import type { AssetResponse } from '#/dataInterface'
import { getAttachmentForProcessing } from './transcript.utils'

/**
 * Audio length in seconds from the backend: `undefined` while loading, `null` when it can't be known (no attachment,
 * the backend couldn't read it, or the request failed). Cached, so screens asking about the same file share one
 * request.
 */
export function useTranscriptionSourceSeconds(
  asset: AssetResponse,
  questionXpath: string,
  submission: DataResponse,
): number | null | undefined {
  const attachment = getAttachmentForProcessing(questionXpath, submission)
  const attachmentUid = typeof attachment === 'string' ? undefined : attachment.uid
  const attachmentUids = useMemo(() => (attachmentUid ? [attachmentUid] : []), [attachmentUid])

  // Silent, because it's only an estimate: a failure just hides it instead of showing an error toast.
  const { durationsByUid, isError } = useAudioDurations(attachmentUids, asset.uid, { silenceErrors: true })

  if (!attachmentUid) {
    return null
  }
  const seconds = durationsByUid.get(attachmentUid)
  return seconds === undefined && isError ? null : seconds
}
