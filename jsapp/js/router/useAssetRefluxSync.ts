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

    // A save returns the whole asset, so it goes straight into the cache
    const applySavedAsset = async (savedAsset: AssetResponse) => {
      // Cancelling the first load would leave the query empty
      if (savedAsset.uid !== assetUid || queryClient.getQueryData<assetsRetrieveResponse>(queryKey)?.status !== 200) {
        return
      }

      // A refetch in flight may predate the save, and would undo it on landing. Exact, as the asset's sub-resources
      // (submissions etc.) share this key prefix.
      await queryClient.cancelQueries({ queryKey, exact: true })
      queryClient.setQueryData<assetsRetrieveResponse>(queryKey, (cached) =>
        cached?.status === 200
          ? { ...cached, data: getNewerAsset(cached.data as unknown as AssetResponse, savedAsset) as unknown as Asset }
          : cached,
      )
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
