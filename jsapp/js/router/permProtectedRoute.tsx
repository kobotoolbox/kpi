import React, { Suspense, useEffect } from 'react'
import { type Params, useParams } from 'react-router-dom'
import { ServerError } from '#/api/ServerError'
import type { OrvalFetchError } from '#/api/onErrorDefaultHandler'
import { useAssetQuery } from '#/api/useAssetQuery'
import { getAuthGateDecision } from '#/auth/authGate'
import { useAuthStatus } from '#/auth/useAuthStatus'
import { useGoToLogin } from '#/auth/useGoToLogin'
import LoadingSpinner from '#/components/common/loadingSpinner'
import type { PermissionCodename } from '#/components/permissions/permConstants'
import { userCan, userCanPartially } from '#/components/permissions/utils'
import { decodeURLParamWithSlash } from '#/components/processing/routes.utils'
import type { AssetResponse } from '#/dataInterface'
import RouteGuardSpinner from '#/router/RouteGuardSpinner'
import AccessDenied from '#/router/accessDenied'
import { notify } from '#/utils'
import { useAssetRefluxSync } from './useAssetRefluxSync'

interface PermProtectedRouteProps {
  /** The target route component, rendered with the route `params`. */
  protectedComponent: React.ElementType
  /** The list of permissions needed to be able to see the route. */
  requiredPermissions: PermissionCodename[]
  /** Whether all permissions of `requiredPermissions` are required or only one of them */
  requireAll?: boolean
}

interface AssetAccessDeniedProps {
  /** Status the asset request failed with. Absent when the permissions said no, or no response came. */
  errorStatus?: number
  errorMessage?: string
}

/**
 * What an asset route shows once it has turned somebody away. With no session the refusal may be premature, so the
 * login screen gets a turn first, carrying this route in `next`.
 */
function AssetAccessDenied({ errorStatus, errorMessage }: AssetAccessDeniedProps) {
  const { data: authStatus, isLoading, isError } = useAuthStatus()
  const goToLogin = useGoToLogin()

  // A 401 on the asset load has already invalidated this reading (see `#/auth/authChangeWatcher`), so a session that
  // just ended turns into a redirect as soon as the re-read lands - the refusal below only flashes until then.
  const decision = getAuthGateDecision({ authStatus, isAuthStatusLoading: isLoading, isAuthStatusCheckFailed: isError })

  // Signing in will not fix a 5xx. `checkFailed` keeps the refusal too, as the asset error says more than a
  // session-check failure would.
  const shouldGoToLogin = decision === 'redirect' && (!errorStatus || errorStatus < 500)

  useEffect(() => {
    if (shouldGoToLogin) {
      goToLogin()
    }
  }, [shouldGoToLogin, goToLogin])

  // Navigation happens in an effect, so the spinner also covers the render that starts it.
  if (shouldGoToLogin || decision === 'wait') {
    return <RouteGuardSpinner />
  }

  return <AccessDenied errorMessage={errorMessage} />
}

function getLoadFailure(error: OrvalFetchError): AssetAccessDeniedProps {
  if (error instanceof ServerError) {
    const { status, statusText } = error.response
    return { errorStatus: status, errorMessage: `${status}: ${error.detail || statusText}` }
  }
  return { errorMessage: error.message }
}

/** Whether the server refused the asset, rather than failing to load it this once. */
const isAccessRefused = (error: OrvalFetchError) =>
  error instanceof ServerError && [401, 403, 404].includes(error.response.status)

function hasRequiredPermissions(asset: AssetResponse, requiredPermissions: PermissionCodename[], requireAll: boolean) {
  // Partial permission is as good as full here
  const hasPermission = (permission: PermissionCodename) =>
    userCan(permission, asset) || userCanPartially(permission, asset)
  return requireAll ? requiredPermissions.every(hasPermission) : requiredPermissions.some(hasPermission)
}

/** The route params, with a slash-encoded `xpath` decoded. */
function decodeParams(params: Readonly<Params<string>>) {
  return params.xpath ? { ...params, xpath: decodeURLParamWithSlash(params.xpath) } : params
}

/**
 * A gateway component for rendering the route only for a user who has permission to view it. Should be used only for
 * asset routes. Route components read the asset with `useAssetQuery`, from the cache this fills.
 */
export default function PermProtectedRoute({
  protectedComponent: ProtectedComponent,
  requiredPermissions,
  requireAll = false,
}: PermProtectedRouteProps) {
  const params = useParams()
  const assetQuery = useAssetQuery(params.uid)
  useAssetRefluxSync(params.uid)

  // A refresh that fails without refusing access keeps the page, which may hold unsaved work
  const isRefreshFailed = assetQuery.isRefetchError && !isAccessRefused(assetQuery.error)
  // Not while a refetch is still in flight, e.g. after a remount
  const shouldReportRefreshFailure = isRefreshFailed && !assetQuery.isFetching

  useEffect(() => {
    if (shouldReportRefreshFailure) {
      // The id keeps repeated failures to one toast
      notify.error(
        t('Could not refresh this page, so it may be out of date.'),
        { id: `asset-refresh-failed-${params.uid}` },
        String(assetQuery.error),
      )
    }
  }, [shouldReportRefreshFailure, assetQuery.error, params.uid])

  if (assetQuery.isError && !isRefreshFailed) {
    return <AssetAccessDenied {...getLoadFailure(assetQuery.error)} />
  }

  if (!assetQuery.data) {
    return <RouteGuardSpinner />
  }

  if (!hasRequiredPermissions(assetQuery.data, requiredPermissions, requireAll)) {
    return <AssetAccessDenied />
  }

  return (
    <Suspense fallback={<LoadingSpinner />}>
      {/* Keyed, so class components that load on mount start over for another asset */}
      <ProtectedComponent key={params.uid} params={decodeParams(params)} />
    </Suspense>
  )
}
