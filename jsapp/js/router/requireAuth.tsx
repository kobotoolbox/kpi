import type React from 'react'
import { Suspense, useEffect } from 'react'
import { getAuthGateDecision } from '#/auth/authGate'
import { useAuthStatus } from '#/auth/useAuthStatus'
import { useGoToLogin } from '#/auth/useGoToLogin'
import { AuthCheckFailedCard } from './AuthCheckFailed'
import { RequireOrg } from './RequireOrg'
import RouteGuardSpinner from './RouteGuardSpinner'

interface Props {
  children: React.ReactNode
}

/** The routes that need a session. Without it sends user to the login screen keeping the destination in `?next=` */
export default function RequireAuth({ children }: Props) {
  const { data: authStatus, isLoading, isError } = useAuthStatus()
  const goToLogin = useGoToLogin()

  const decision = getAuthGateDecision({ authStatus, isAuthStatusLoading: isLoading, isAuthStatusCheckFailed: isError })

  useEffect(() => {
    if (decision === 'redirect') {
      goToLogin()
    }
  }, [decision, goToLogin])

  // The same answer `allRoutes` gives for a failed `/me/`, with a way out that is not the login screen
  if (decision === 'checkFailed') {
    return <AuthCheckFailedCard />
  }

  if (decision !== 'allow') {
    return <RouteGuardSpinner />
  }

  return (
    <Suspense fallback={null}>
      <RequireOrg>{children}</RequireOrg>
    </Suspense>
  )
}
