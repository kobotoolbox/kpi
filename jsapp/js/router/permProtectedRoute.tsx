import { observer } from 'mobx-react-lite'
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
import { FeatureFlag, useFeatureFlag } from '#/featureFlags'
import RouteGuardSpinner from '#/router/RouteGuardSpinner'
import AccessDenied from '#/router/accessDenied'
import profileStore from '#/stores/profile'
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
 * login screen gets a turn first, carrying this route in `next`. An `observer` because the flag-off path reads
 * `profileStore`.
 */
const AssetAccessDenied = observer(function AssetAccessDenied({ errorStatus, errorMessage }: AssetAccessDeniedProps) {
  const { data: authStatus, isLoading, isError } = useAuthStatus()
  const isAuthRedesignEnabled = useFeatureFlag(FeatureFlag.authRedesignEnabled)
  const goToLogin = useGoToLogin()

  // A 401 on the asset load has already invalidated this reading (see `#/auth/authChangeWatcher`), so a session that
  // just ended turns into a redirect as soon as the re-read lands - the refusal below only flashes until then.
  const decision = getAuthGateDecision(
    isAuthRedesignEnabled
      ? { authStatus, isAuthStatusLoading: isLoading, isAuthStatusCheckFailed: isError, isLegacyLoggedIn: false }
      : {
          // With the flag off the session query never runs, so nothing it holds is an answer - a disabled query still
          // hands back whatever is in the cache. `/me/` is the only reading there is, and one that failed or has not
          // arrived must not pass for "signed out", or this bounces off the login screen.
          authStatus: undefined,
          isAuthStatusLoading: !profileStore.isAuthStateKnown,
          isAuthStatusCheckFailed: profileStore.isAuthStateCheckFailed,
          isLegacyLoggedIn: profileStore.isLoggedIn,
        },
  )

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
})

function getLoadFailure(error: OrvalFetchError): AssetAccessDeniedProps {
  if (error instanceof ServerError) {
    const { status, statusText } = error.response
    return { errorStatus: status, errorMessage: `${status}: ${error.detail || statusText}` }
  }
  return { errorMessage: error.message }
}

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

  // Also when a refetch fails, e.g. after the user lost access
  if (assetQuery.isError) {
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
