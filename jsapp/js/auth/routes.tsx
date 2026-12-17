import React from 'react'

import { Navigate, Route } from 'react-router-dom'
import AuthContainer from '#/auth/AuthContainer/AuthContainer'
import RequireAnonymous from '#/router/RequireAnonymous'
import { AUTH_ROUTES, ROUTES } from '#/router/routerConstants'
import AuthAppProviders from './AuthAppProviders'
import AuthChangeRedirector from './AuthChangeRedirector'

const LoginRoute = React.lazy(() => import(/* webpackPrefetch: true */ './LoginRoute/LoginRoute'))
const RegisterRoute = React.lazy(() => import(/* webpackPrefetch: true */ './RegisterRoute/RegisterRoute'))
const ActivateAccountRoute = React.lazy(
  () => import(/* webpackPrefetch: true */ './ActivateAccountRoute/ActivateAccountRoute'),
)
const ResetPasswordRoute = React.lazy(
  () => import(/* webpackPrefetch: true */ './ResetPasswordRoute/ResetPasswordRoute'),
)
const NewPasswordRoute = React.lazy(() => import(/* webpackPrefetch: true */ './NewPasswordRoute/NewPasswordRoute'))
const ProviderLoginRoute = React.lazy(() => import(/* webpackPrefetch: true */ './ProviderRoute/ProviderLoginRoute'))
const ProviderSignupRoute = React.lazy(() => import(/* webpackPrefetch: true */ './ProviderRoute/ProviderSignupRoute'))
const ProviderProvisioningRoute = React.lazy(
  () => import(/* webpackPrefetch: true */ './ProviderRoute/ProviderProvisioningRoute'),
)

/**
 * The authentication screens you reach without a session.
 *
 * Mounted next to `<App />` rather than inside it, so none of the logged in chrome applies - see
 * `#/router/router`. The parent route holds the providers, so a new screen is a single `<Route>`.
 */
export default function authRoutes() {
  return (
    <Route
      path={ROUTES.AUTH_ROOT}
      element={
        <AuthAppProviders>
          <AuthChangeRedirector />
          <AuthContainer />
        </AuthAppProviders>
      }
    >
      {/* The two screens a session makes pointless */}
      <Route
        path={AUTH_ROUTES.LOGIN}
        element={
          <RequireAnonymous>
            <LoginRoute />
          </RequireAnonymous>
        }
      />
      <Route
        path={AUTH_ROUTES.SIGNUP}
        element={
          <RequireAnonymous>
            <RegisterRoute />
          </RequireAnonymous>
        }
      />

      <Route path={AUTH_ROUTES.CONFIRM_EMAIL} element={<ActivateAccountRoute />} />
      <Route path={AUTH_ROUTES.RESET_PASSWORD} element={<ResetPasswordRoute />} />
      <Route path={AUTH_ROUTES.NEW_PASSWORD} element={<NewPasswordRoute />} />

      {/*
        The single sign-on flow. `PROVIDER_SIGNUP` is also where allauth returns the browser after the
        provider round trip, whatever the outcome - see `ProviderSignupRoute`.
      */}
      <Route path={AUTH_ROUTES.PROVIDER_SIGNUP} element={<ProviderSignupRoute />} />
      <Route path={AUTH_ROUTES.PROVIDER_LOGIN} element={<ProviderLoginRoute />} />
      <Route path={AUTH_ROUTES.PROVIDER_PROVISIONING} element={<ProviderProvisioningRoute />} />

      {/* Anything else under `/auth`, such as an old or mistyped link, starts over at the login screen */}
      <Route path='*' element={<Navigate to={AUTH_ROUTES.LOGIN} replace />} />
    </Route>
  )
}
