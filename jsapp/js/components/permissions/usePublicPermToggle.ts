import { useMutationState, useQueryClient } from '@tanstack/react-query'
import { actions } from '#/actions'
import {
  getAssetsPermissionAssignmentsCreateMutationKey,
  getAssetsPermissionAssignmentsDestroyMutationKey,
  useAssetsPermissionAssignmentsCreate,
  useAssetsPermissionAssignmentsDestroy,
} from '#/api/react-query/manage-permissions'
import { getAssetsRetrieveQueryKey } from '#/api/react-query/manage-projects-and-library-content'
import type { PermissionResponse } from '#/dataInterface'
import { ANON_USERNAME_URL } from '#/users/utils'
import { notify } from '#/utils'
import permConfig from './permConfig'
import type { PermissionCodename } from './permConstants'

type PublicPermVariables =
  | { uidAsset: string; data: { user: string; permission: string } }
  | { uidAsset: string; uidPermissionAssignment: string }

const PUBLIC_PERM_MUTATION_KEYS = [
  getAssetsPermissionAssignmentsCreateMutationKey(),
  getAssetsPermissionAssignmentsDestroyMutationKey(),
].map((mutationKey) => JSON.stringify(mutationKey))

/** Resolves once the asset's next reflux load settles. The bridge starts one after every successful change. */
function waitForLegacyAssetLoad(assetUid: string) {
  return new Promise<void>((resolve) => {
    const done = () => {
      unlisteners.forEach((unlisten) => unlisten())
      resolve()
    }
    const unlisteners = [
      actions.resources.loadAsset.completed.listen((asset) => asset?.uid === assetUid && done()),
      actions.resources.loadAsset.failed.listen(done),
    ]
  })
}

/**
 * Reads and toggles the anonymous user's permissions, one change at a time per asset. The backend links them:
 * removing `view_asset` also removes `view_submissions` and `add_submissions`, and granting either grants `view_asset`.
 *
 * A change stays pending until both the reflux asset (`SharingForm`) and the react-query asset are refreshed. It's read
 * from the query client, so every switch using this hook sees it.
 */
export function usePublicPermToggle(assetUid: string, publicPerms: PermissionResponse[]) {
  const queryClient = useQueryClient()

  // No `onError`, so the default handler shows the error with the backend's message
  const mutation = {
    onSuccess: () => waitForLegacyAssetLoad(assetUid),
    onSettled: () => queryClient.invalidateQueries({ queryKey: getAssetsRetrieveQueryKey(assetUid) }),
  }
  const createPermission = useAssetsPermissionAssignmentsCreate({ mutation })
  const destroyPermission = useAssetsPermissionAssignmentsDestroy({ mutation })

  const pendingChanges = useMutationState({
    filters: {
      status: 'pending',
      predicate: ({ options, state }) =>
        PUBLIC_PERM_MUTATION_KEYS.includes(JSON.stringify(options.mutationKey)) &&
        (state.variables as PublicPermVariables | undefined)?.uidAsset === assetUid,
    },
    select: ({ state }) => state.variables as PublicPermVariables,
  })
  const isSaving = pendingChanges.length > 0

  const findPublicPerm = (permCodename: PermissionCodename) => {
    const permissionUrl = permConfig.getPermissionByCodename(permCodename)?.url
    return publicPerms.find((perm) => perm.permission === permissionUrl)
  }

  // Where the pending change takes this permission, so its switch moves right away
  const getPendingTarget = (permCodename: PermissionCodename) => {
    const change = pendingChanges[0]
    if (!change) {
      return undefined
    }
    if ('data' in change) {
      return permConfig.getPermission(change.data.permission)?.codename === permCodename ? true : undefined
    }
    return findPublicPerm(permCodename)?.url.endsWith(`/${change.uidPermissionAssignment}/`) ? false : undefined
  }

  const togglePublicPerm = (permCodename: PermissionCodename) => {
    if (isSaving) {
      return
    }

    const permission = findPublicPerm(permCodename)
    const permissionUrl = permConfig.getPermissionByCodename(permCodename)?.url
    const assignmentUid = permission?.url.split('/').filter(Boolean).at(-1)

    if (permission && assignmentUid) {
      destroyPermission.mutate({ uidAsset: assetUid, uidPermissionAssignment: assignmentUid })
    } else if (!permission && permissionUrl) {
      createPermission.mutate({ uidAsset: assetUid, data: { user: ANON_USERNAME_URL, permission: permissionUrl } })
    } else {
      notify.error(t('Failed to update permissions'))
    }
  }

  return {
    hasPublicPerm: (permCodename: PermissionCodename) =>
      getPendingTarget(permCodename) ?? Boolean(findPublicPerm(permCodename)),
    /** Any change can affect the other switches, so they all wait for it */
    isSaving,
    togglePublicPerm,
  }
}
