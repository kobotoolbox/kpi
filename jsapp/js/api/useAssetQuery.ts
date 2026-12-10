import type { OrvalFetchError } from '#/api/onErrorDefaultHandler'
import {
  type assetsRetrieveResponse,
  getAssetsRetrieveQueryKey,
  useAssetsRetrieve,
} from '#/api/react-query/manage-projects-and-library-content'
import type { AssetResponse } from '#/dataInterface'
import { ServerError } from './ServerError'

// TODO: stop casting this as AssetResponse once the OpenAPI schema describes the whole asset
const selectAsset = (response: assetsRetrieveResponse) =>
  response.status === 200 ? (response.data as unknown as AssetResponse) : undefined

// A server answer won't change on retry, so the route guard shows it right away
const retryNetworkErrors = (failureCount: number, error: OrvalFetchError) =>
  failureCount < 3 && !(error instanceof ServerError)

/**
 * The asset of an asset route, from the cache `PermProtectedRoute` fills. That guard reports failures, so no toast.
 *
 * Use it instead of `useAssetsRetrieve` for the `staleTime`, so a page mounting behind the route guard doesn't refetch.
 */
export const useAssetQuery = (uid: string | undefined) =>
  useAssetsRetrieve<AssetResponse | undefined, OrvalFetchError>(uid ?? '', undefined, {
    query: {
      queryKey: getAssetsRetrieveQueryKey(uid ?? ''),
      enabled: Boolean(uid),
      select: selectAsset,
      staleTime: 1000 * 10, // 10 seconds
      retry: retryNetworkErrors,
      throwOnError: () => false,
    },
  })
