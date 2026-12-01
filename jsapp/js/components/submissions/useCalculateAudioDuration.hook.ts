import { type Query, useQueries } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ServerError } from '#/api/ServerError'
import { assetsAttachmentsAudioDurationCreate } from '#/api/react-query/survey-data'
import type { SubmissionResponse } from '#/dataInterface'

interface UseCalculateAudioDurationReturn {
  duration: number
  isLoading: boolean
  isError: boolean
  errorMessage: string | null
}

interface UseCalculateAudioDurationParams {
  selectedSubmissions: SubmissionResponse[]
  fieldId: string
  assetUid: string
}

interface UseAudioDurationsReturn {
  /** Backend-calculated duration (in whole seconds) keyed by attachment uid. */
  durationsByUid: Map<string, number | null>
  duration: number
  isLoading: boolean
  isError: boolean
  errorMessage: string | null
}

interface UseAudioDurationsOptions {
  /** Skip the default error toast, for callers that handle a missing duration themselves. */
  silenceErrors?: boolean
}

const MAXIMUM_AUDIO_DURATION_BATCH_SIZE = 50

function is504Error(error: unknown): boolean {
  return (error as ServerError)?.response?.status === 504
}

/** Splits attachment uids into batches the backend endpoint can handle. */
function toBatches(attachmentUids: string[]): string[][] {
  const result: string[][] = []
  for (let i = 0; i < attachmentUids.length; i += MAXIMUM_AUDIO_DURATION_BATCH_SIZE) {
    result.push(attachmentUids.slice(i, i + MAXIMUM_AUDIO_DURATION_BATCH_SIZE))
  }
  return result
}

/**
 * Fetches backend-calculated audio durations for the given attachment uids.
 *
 * This is the single source of truth for audio duration across the app: both
 * the data table cells and the bulk processing modals rely on it so their
 * totals always agree. It intentionally does not use the browser's
 * `HTMLAudioElement.duration`, which rounds differently and decodes a different
 * value than the backend.
 */
export function useAudioDurations(
  attachmentUids: string[],
  assetUid: string,
  options: UseAudioDurationsOptions = {},
): UseAudioDurationsReturn {
  const batches = useMemo(() => toBatches(attachmentUids), [attachmentUids])

  return useQueries({
    queries: batches.map((batch) => {
      return {
        queryKey: ['audioDurations', assetUid, batch],
        queryFn: () => assetsAttachmentsAudioDurationCreate(assetUid, { attachment_uids: batch }),
        retry: (failureCount: number, error: unknown) => is504Error(error) && failureCount < 2,
        retryDelay: (attemptIndex: number) => 2 ** attemptIndex * 1000,
        // A known duration never changes, so don't re-run ffprobe for it on every mount and window focus. A missing one
        // (`null` after an ffprobe timeout, or a uid the backend skipped) goes stale right away, so it gets retried.
        staleTime: (query: Query<Awaited<ReturnType<typeof assetsAttachmentsAudioDurationCreate>>>) => {
          const attachments = query.state.data?.data.attachments ?? []
          const isComplete = batch.every((uid) =>
            attachments.some((attachment) => attachment.uid === uid && attachment.seconds !== null),
          )
          return isComplete ? Number.POSITIVE_INFINITY : 0
        },
        ...(options.silenceErrors ? { throwOnError: false } : {}),
      }
    }),
    // We need `combine` here as useQueries returns an array of data for each query. This allows us to check among all
    // results and therefore keep the expected hook structure
    combine: (results) => {
      const isLoading = results.some((r) => r.isLoading || r.isFetching)
      const isError = results.some((r) => r.isError)
      const firstError = results.find((r) => r.isError)?.error

      // react-query keeps the last successful data through a background refetch
      // and an attachment's duration doesn't change, so clearing it would only make the UI flicker
      const durationsByUid = new Map<string, number | null>()
      for (const result of results) {
        for (const attachment of result.data?.data.attachments ?? []) {
          durationsByUid.set(attachment.uid, attachment.seconds)
        }
      }

      return {
        durationsByUid,
        isLoading,
        isError,
        errorMessage: isError
          ? is504Error(firstError)
            ? t('Failed to calculate audio duration after multiple attempts. Please try again.')
            : ((firstError as ServerError | undefined)?.toString() ?? t('Failed to calculate audio duration.'))
          : null,
        duration: isLoading || isError ? 0 : results.reduce((sum, r) => sum + (r.data?.data.total ?? 0), 0),
      }
    },
  })
}

export function useCalculateAudioDuration({
  selectedSubmissions,
  fieldId,
  assetUid,
}: UseCalculateAudioDurationParams): UseCalculateAudioDurationReturn {
  const attachmentUids = useMemo(
    () =>
      selectedSubmissions
        .flatMap((submission) => submission._attachments || [])
        .filter((attachment) => attachment.question_xpath === fieldId)
        .map((attachment) => attachment.uid),
    [selectedSubmissions, fieldId],
  )

  const { duration, isLoading, isError, errorMessage } = useAudioDurations(attachmentUids, assetUid)
  return { duration, isLoading, isError, errorMessage }
}
