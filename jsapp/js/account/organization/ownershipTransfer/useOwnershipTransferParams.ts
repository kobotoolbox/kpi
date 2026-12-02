import { useSearchParams } from 'react-router-dom'
import type { OwnershipTransferIds } from './ownershipTransferToShow'

const TRANSFER_PARAM = 'organization_ownership_transfer'
const ORG_PARAM = 'organization_id'

/** Reads ownership transfer data from the search params of the link in the transfer request email. */
export function useOwnershipTransferParams() {
  const [searchParams, setSearchParams] = useSearchParams()
  const transferUid = searchParams.get(TRANSFER_PARAM)
  const orgId = searchParams.get(ORG_PARAM)
  const ids: OwnershipTransferIds | null = transferUid && orgId ? { transferUid, orgId } : null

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

  return { ids, clear }
}
