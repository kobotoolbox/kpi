import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { actions } from '#/actions'
import type { Asset } from '#/api/models/asset'
import { invalidateItem } from '#/api/mutation-defaults/common'
import {
  type assetsRetrieveResponse,
  getAssetsRetrieveQueryKey,
} from '#/api/react-query/manage-projects-and-library-content'
import { getNewerAsset } from '#/assetUtils'
import type { AssetResponse } from '#/dataInterface'

/**
 * Keeps the asset query current after Reflux mutations that change it, as nothing else updates the query for them.
 * Orval mutations fire the same actions through `#/api/reflux-bridge`, so they're covered too.
 *
 * TODO: when switching these to Orval, move the invalidation to `jsapp/js/api/mutation-defaults`.
 */
export function useAssetRefluxSync(assetUid: string | undefined) {
  const queryClient = useQueryClient()

  useEffect(() => {
    if (!assetUid) {
      return
    }
    const queryKey = getAssetsRetrieveQueryKey(assetUid)

    // Cancels a refetch in flight, as it may have started before this change
    const invalidateAsset = () => invalidateItem(queryKey, queryClient)

    // A save returns the whole asset, so it goes straight into the cache, even before the first load lands
    const applySavedAsset = async (savedAsset: AssetResponse) => {
      if (savedAsset.uid !== assetUid) {
        return
      }

      // A fetch in flight may predate the save and undo it. Exact, so queries nested under this key keep running.
      await queryClient.cancelQueries({ queryKey, exact: true })
      queryClient.setQueryData<assetsRetrieveResponse>(queryKey, (cached) => {
        const cachedAsset = cached?.status === 200 ? (cached.data as unknown as AssetResponse) : null
        return {
          status: 200,
          // Before the first load lands there's no response to take them from
          headers: cached?.headers ?? new Headers(),
          data: getNewerAsset(cachedAsset, savedAsset) as unknown as Asset,
        }
      })
    }

    const unlisteners = [
      actions.resources.updateAsset.completed.listen(applySavedAsset),
      actions.resources.deployAsset.completed.listen(invalidateAsset),
      actions.resources.setDeploymentActive.completed.listen(invalidateAsset),
      actions.permissions.assignAssetPermission.completed.listen(invalidateAsset),
      actions.permissions.removeAssetPermission.completed.listen(invalidateAsset),
      actions.permissions.bulkSetAssetPermissions.completed.listen(invalidateAsset),
      actions.permissions.copyPermissionsFrom.completed.listen(invalidateAsset),
    ]
    return () => {
      unlisteners.forEach((clb) => clb())
    }
  }, [assetUid, queryClient])
}
