import React, { useEffect, useState } from 'react'
import { useSafeUsernameStorageKey } from '#/hooks/useSafeUsernameStorageKey'
import OwnershipTransferInProgressAlert from './OwnershipTransferInProgressAlert'
import { useOwnershipTransferInProgress } from './useOwnershipTransferInProgress'

interface OwnershipTransferInProgressBannerProps {
  username: string
}

const BANNER_DISMISSAL_VALUE = 'dismissed'

/**
 * Shows the new and the previous owner of the team that its projects are still moving, until they dismiss it or the
 * move finishes. Dismissal is stored in `localStorage` per transfer.
 */
export default function OwnershipTransferInProgressBanner({ username }: OwnershipTransferInProgressBannerProps) {
  // Runs even after dismissal, as it also refreshes the organization once the move finishes.
  const transferInProgress = useOwnershipTransferInProgress(username)
  const [isBannerDismissed, setIsBannerDismissed] = useState<boolean | undefined>()
  const localStorageKey = useSafeUsernameStorageKey(
    transferInProgress ? `kpiOwnershipTransferInProgressBanner-${transferInProgress.transfer.uid}` : undefined,
    username,
  )

  useEffect(() => {
    if (localStorageKey) {
      setIsBannerDismissed(localStorage.getItem(localStorageKey) === BANNER_DISMISSAL_VALUE)
    }
  }, [localStorageKey])

  function handleCloseBanner() {
    if (localStorageKey) {
      localStorage.setItem(localStorageKey, BANNER_DISMISSAL_VALUE)
      setIsBannerDismissed(true)
    }
  }

  if (!transferInProgress || isBannerDismissed !== false) {
    return null
  }

  const { transfer, isRecipient } = transferInProgress
  return (
    <OwnershipTransferInProgressAlert
      isRecipient={isRecipient}
      teamName={transfer.organization_name}
      otherUsername={isRecipient ? transfer.sender : transfer.recipient}
      onClose={handleCloseBanner}
    />
  )
}
