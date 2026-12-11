import React from 'react'

import cx from 'classnames'

import { Link, NavLink, useLocation } from 'react-router-dom'
import { ACCOUNT_ROUTES } from '#/account/routes.constants'
import securityStyles from '#/account/security/securityRoute.module.scss'
import { getAuthRouteWithNext } from '#/auth/nextUrl'
import Button from '#/components/common/button'
import envStore from '#/envStore'
import { AUTH_ROUTES } from '#/router/routerConstants'
import { useProfile } from '#/stores/useProfile'
import { getConnectedApp } from '../sso/sso.utils'
import styles from './passwordSection.module.scss'

const HIDDEN_TOKEN_VALUE = '● '.repeat(10)

export default function PasswordSection() {
  const { currentLoggedAccount } = useProfile()
  const connectedApp = getConnectedApp(envStore.data, currentLoggedAccount)
  const { pathname, search } = useLocation()
  // As `next`, so the reset screen's "Go back" returns here
  const resetPasswordRoute = getAuthRouteWithNext(AUTH_ROUTES.RESET_PASSWORD, pathname + search)

  return (
    <section className={securityStyles.securitySection}>
      <div className={securityStyles.securitySectionTitle}>
        <h2 className={securityStyles.securitySectionTitleText}>{t('Password')}</h2>
      </div>

      {connectedApp?.managed ? (
        <div className={cx(securityStyles.securitySectionBody, styles.notPermitted)}>
          {t('Basic authentication not permitted')}
        </div>
      ) : (
        <>
          <div className={securityStyles.securitySectionBody}>
            <p className={styles.passwordDisplay}>{HIDDEN_TOKEN_VALUE}</p>
          </div>

          <div className={styles.options}>
            <Link to={resetPasswordRoute}>
              <Button label={t('Forgot password')} size='m' type='text' />
            </Link>

            <NavLink to={`${ACCOUNT_ROUTES.CHANGE_PASSWORD}`}>
              <Button
                label={t('Update')}
                size='m'
                type='primary'
                onClick={() => {
                  /*TODO: Handle NavLink and Button*/
                }}
              />
            </NavLink>
          </div>
        </>
      )}
    </section>
  )
}
