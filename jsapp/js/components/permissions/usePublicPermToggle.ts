import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import {
  useAssetsPermissionAssignmentsCreate,
  useAssetsPermissionAssignmentsDestroy,
} from '#/api/react-query/manage-permissions'
import { getAssetsRetrieveQueryKey } from '#/api/react-query/manage-projects-and-library-content'
import type { PermissionResponse } from '#/dataInterface'
import { ANON_USERNAME_URL } from '#/users/utils'
import { notify } from '#/utils'
import permConfig from './permConfig'
import type { PermissionCodename } from './permConstants'

/**
 * Reads and toggles the anonymous user's permissions. `isPending` lasts until the parent passes refreshed
 * `publicPerms`, so a switch doesn't flick back to its old state while the refetch is in flight.
 *
 * Legacy `SharingForm` gets that refresh through the reflux bridge, react-query parents through the invalidation here.
 */
export function usePublicPermToggle(assetUid: string, publicPerms: PermissionResponse[]) {
  const queryClient = useQueryClient()
  const [isPending, setIsPending] = useState(false)

  useEffect(() => setIsPending(false), [publicPerms])

  const mutation = {
    onSettled: () => queryClient.invalidateQueries({ queryKey: getAssetsRetrieveQueryKey(assetUid) }),
    // A failure brings no new `publicPerms`
    onError: () => setIsPending(false),
  }
  const createPermission = useAssetsPermissionAssignmentsCreate({ mutation })
  const destroyPermission = useAssetsPermissionAssignmentsDestroy({ mutation })

  const findPublicPerm = (permCodename: PermissionCodename) => {
    const permissionUrl = permConfig.getPermissionByCodename(permCodename)?.url
    return publicPerms.find((perm) => perm.permission === permissionUrl)
  }

  const hasPublicPerm = (permCodename: PermissionCodename) => Boolean(findPublicPerm(permCodename))

  const togglePublicPerm = (permCodename: PermissionCodename) => {
    const permission = findPublicPerm(permCodename)
    const permissionUrl = permConfig.getPermissionByCodename(permCodename)?.url
    const assignmentUid = permission?.url.split('/').filter(Boolean).at(-1)

    if (permission && assignmentUid) {
      setIsPending(true)
      destroyPermission.mutate({ uidAsset: assetUid, uidPermissionAssignment: assignmentUid })
    } else if (!permission && permissionUrl) {
      setIsPending(true)
      createPermission.mutate({ uidAsset: assetUid, data: { user: ANON_USERNAME_URL, permission: permissionUrl } })
    } else {
      notify.error(t('Failed to update permissions'))
    }
  }

  return { isPending, hasPublicPerm, togglePublicPerm }
}
