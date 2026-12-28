import { useState } from 'react'
import type { TranscriptVersionItem, TranslationVersionItem } from '#/components/processing/common/types'

// Module level, so that a dismissed error stays dismissed when its tab is remounted
const dismissedUuids = new Set<string>()

/**
 * The error of a failed latest version, until the user dismisses it. Held back while there is unsaved work, as showing
 * it would unmount the editor and lose the text.
 */
export function useProcessingError(
  latestVersion: TranscriptVersionItem | TranslationVersionItem | undefined,
  hasUnsavedWork: boolean,
) {
  const [, setDismissedUuid] = useState<string>()

  const data = latestVersion?._data
  const isHidden = !latestVersion || hasUnsavedWork || dismissedUuids.has(latestVersion._uuid)
  const errorMessage = !isHidden && data && 'status' in data && data.status === 'failed' ? data.error : undefined

  function dismissError() {
    if (!latestVersion) return
    dismissedUuids.add(latestVersion._uuid)
    // React doesn't watch the Set, so set state to re-render
    setDismissedUuid(latestVersion._uuid)
  }

  return { errorMessage, dismissError }
}
