import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'

const TRANSFER_PARAM = 'organization_ownership_transfer'
const ORG_PARAM = 'organization_id'

interface OwnershipTransferIds {
  transferUid: string
  orgId: string
}

/**
 * Reads the ownership transfer from the search params of the link in the transfer request email.
 *
 * `isOpen` follows the URL, but the ids stick around after `clear()`, so the modal keeps its content while it fades out.
 */
export function useOwnershipTransferParams() {
  const [searchParams, setSearchParams] = useSearchParams()
  const transferUid = searchParams.get(TRANSFER_PARAM)
  const orgId = searchParams.get(ORG_PARAM)
  const isOpen = Boolean(transferUid && orgId)

  const [lastIds, setLastIds] = useState<OwnershipTransferIds | null>(null)
  if (transferUid && orgId && (lastIds?.transferUid !== transferUid || lastIds?.orgId !== orgId)) {
    setLastIds({ transferUid, orgId })
  }

  function clear() {
    setSearchParams(
      (params) => {
        params.delete(TRANSFER_PARAM)
        params.delete(ORG_PARAM)
        return params
      },
      { replace: true },
    )
  }

  return { isOpen, ids: lastIds, clear }
}
