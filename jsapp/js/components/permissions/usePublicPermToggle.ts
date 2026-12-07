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
 * `SharingForm` gets that refresh through the reflux bridge, react-query parents through the invalidation here.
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

  // A permission stops pending only once its own refreshed state matches, so a refresh for another one can't end it
  useEffect(() => {
    setPendingTargets((targets) => {
      const stillPending = Object.entries(targets).filter(
        ([permCodename, target]) => Boolean(findPublicPerm(permCodename as PermissionCodename)) !== target,
      )
      return stillPending.length === Object.keys(targets).length ? targets : Object.fromEntries(stillPending)
    })
  }, [publicPerms])

  // `SharingForm`'s refresh failing brings no new `publicPerms`
  useEffect(() => {
    const unlisten = actions.resources.loadAsset.failed.listen(() => clearPending())
    return () => unlisten()
  }, [])

  const trackRequest = (permCodename: PermissionCodename, request: Promise<unknown>) => {
    // `mutateAsync` rather than per-call callbacks, which TanStack only fires for the latest call. It settles after the
    // invalidation above has refetched.
    request.then(
      () => {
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
