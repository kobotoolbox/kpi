import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { actions } from '#/actions'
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
 * Reads and toggles the anonymous user's permissions. A toggled permission shows its new state right away and stays
 * pending until refreshed `publicPerms` confirm it, or until the save or the refresh fails.
 *
 * `SharingForm` gets the refresh through the reflux bridge, react-query parents through the invalidation below.
 */
export function usePublicPermToggle(assetUid: string, publicPerms: PermissionResponse[]) {
  const queryClient = useQueryClient()
  const queryKey = getAssetsRetrieveQueryKey(assetUid)
  // The state each pending permission is switching to
  const [pendingTargets, setPendingTargets] = useState<Partial<Record<PermissionCodename, boolean>>>({})

  // No `onError` here, so the default handler shows the error with the backend's message
  const mutation = { onSettled: () => queryClient.invalidateQueries({ queryKey }) }
  const createPermission = useAssetsPermissionAssignmentsCreate({ mutation })
  const destroyPermission = useAssetsPermissionAssignmentsDestroy({ mutation })

  const findPublicPerm = (permCodename: PermissionCodename) => {
    const permissionUrl = permConfig.getPermissionByCodename(permCodename)?.url
    return publicPerms.find((perm) => perm.permission === permissionUrl)
  }

  const clearPending = (permCodename?: PermissionCodename) =>
    setPendingTargets((targets) => {
      if (!permCodename) {
        return {}
      }
      const { [permCodename]: _cleared, ...rest } = targets
      return rest
    })

  // Only a permission's own refreshed state ends its wait, not a refresh for another one
  useEffect(() => {
    setPendingTargets((targets) => {
      const stillPending = Object.entries(targets).filter(
        ([permCodename, target]) => Boolean(findPublicPerm(permCodename as PermissionCodename)) !== target,
      )
      // Same object when nothing changed, to skip a re-render
      return stillPending.length === Object.keys(targets).length ? targets : Object.fromEntries(stillPending)
    })
  }, [publicPerms])

  // `SharingForm`'s refresh failing brings no new `publicPerms`
  useEffect(() => {
    const unlisten = actions.resources.loadAsset.failed.listen(() => clearPending())
    return () => unlisten()
  }, [])

  const trackRequest = (permCodename: PermissionCodename, request: Promise<unknown>) => {
    // Not per-call callbacks, which TanStack fires only for the latest call. Settles after the invalidation refetched.
    request.then(
      () => {
        // A failed react-query refetch brings no new `publicPerms` either
        if (queryClient.getQueryState(queryKey)?.status === 'error') {
          clearPending(permCodename)
        }
      },
      () => clearPending(permCodename),
    )
  }

  const togglePublicPerm = (permCodename: PermissionCodename) => {
    if (pendingTargets[permCodename] !== undefined) {
      return
    }

    const permission = findPublicPerm(permCodename)
    const permissionUrl = permConfig.getPermissionByCodename(permCodename)?.url
    const assignmentUid = permission?.url.split('/').filter(Boolean).at(-1)

    if (permission && assignmentUid) {
      setPendingTargets((targets) => ({ ...targets, [permCodename]: false }))
      trackRequest(
        permCodename,
        destroyPermission.mutateAsync({ uidAsset: assetUid, uidPermissionAssignment: assignmentUid }),
      )
    } else if (!permission && permissionUrl) {
      setPendingTargets((targets) => ({ ...targets, [permCodename]: true }))
      trackRequest(
        permCodename,
        createPermission.mutateAsync({
          uidAsset: assetUid,
          data: { user: ANON_USERNAME_URL, permission: permissionUrl },
        }),
      )
    } else {
      notify.error(t('Failed to update permissions'))
    }
  }

  return {
    hasPublicPerm: (permCodename: PermissionCodename) =>
      pendingTargets[permCodename] ?? Boolean(findPublicPerm(permCodename)),
    isPublicPermPending: (permCodename: PermissionCodename) => pendingTargets[permCodename] !== undefined,
    togglePublicPerm,
  }
}
