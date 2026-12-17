import React, { useState, useEffect } from 'react'

import classnames from 'classnames'
import { pick } from 'lodash-es'
import { when } from 'mobx'
import { Link, useLocation } from 'react-router-dom'
import { useMfaStatus } from '#/account/security/mfa/mfa.api'
import { fetchPatch } from '#/api'
import { endpoints } from '#/api.endpoints'
import { REQUEST_WIDE_ERROR_KEYS, flattenErrorBody } from '#/api/flattenErrorBody'
import MfaCodeInput from '#/auth/MfaCodeInput'
import { getAuthRouteWithNext } from '#/auth/nextUrl'
import LazyPasswordStrength from '#/components/LazyPasswordStrength'
import ButtonNew from '#/components/common/ButtonNew'
import PasswordInput from '#/components/common/PasswordInput'
import Alert from '#/components/common/alert'
import type { FailResponse } from '#/dataInterface'
import envStore from '#/envStore'
import { AUTH_ROUTES } from '#/router/routerConstants'
import profileStore from '#/stores/profile'
import { notify } from '#/utils'
import styles from './updatePasswordForm.module.scss'

const FIELD_REQUIRED_ERROR = t('This field is required.')

/** The backend sends either one message or a list */
function toErrorList(error: string[] | string | undefined) {
  return typeof error === 'string' ? [error] : error
}

/** Messages about the whole request, e.g. a rate limit `detail`. Field errors would show their raw key. */
function getFormError(body: FailResponse['responseJSON']) {
  // An SSO-managed account gets a bare list, which has no keys to pick
  return flattenErrorBody(Array.isArray(body) ? body : pick(body, REQUEST_WIDE_ERROR_KEYS))
}

interface UpdatePasswordFormProps {
  /**
   * Allows doing some actions when password is updated successfully. Regardless
   * of this being used, a success toast notification will be displayed.
   */
  onSuccess?: () => void
}

export default function UpdatePasswordForm(props: UpdatePasswordFormProps) {
  const [isPending, setIsPending] = useState(false)
  const [isEnvStoreReady, setIsEnvStoreReady] = useState(envStore.isReady)

  const [currentPassword, setCurrentPassword] = useState('')
  const [currentPasswordError, setCurrentPasswordError] = useState<string[] | undefined>()
  const [newPassword, setNewPassword] = useState('')
  const [newPasswordError, setNewPasswordError] = useState<string[] | undefined>()
  const [verifyPassword, setVerifyPassword] = useState('')
  const [verifyPasswordError, setVerifyPasswordError] = useState<string[] | undefined>()
  /** A token or recovery code, asked for when 2FA is on */
  const [mfaCode, setMfaCode] = useState('')
  const [mfaCodeError, setMfaCodeError] = useState<string[] | undefined>()
  /** The backend asked for a code, so the field shows even with no 2FA status */
  const [wasCodeAsked, setWasCodeAsked] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)

  const { data: mfaStatus } = useMfaStatus()
  const isCodeNeeded = Boolean(mfaStatus?.isActive) || wasCodeAsked

  const { pathname, search } = useLocation()
  // As `next`, so the reset screen's "Go back" returns here
  const resetPasswordRoute = getAuthRouteWithNext(AUTH_ROUTES.RESET_PASSWORD, pathname + search)

  useEffect(() => {
    when(() => envStore.isReady).then(() => setIsEnvStoreReady(true))
  }, [])

  async function savePassword() {
    let hasErrors = false
    setCurrentPasswordError(undefined)
    setNewPasswordError(undefined)
    setVerifyPasswordError(undefined)
    setMfaCodeError(undefined)
    setFormError(null)

    // None of the inputs can be empty
    if (!currentPassword) {
      setCurrentPasswordError([FIELD_REQUIRED_ERROR])
      hasErrors = true
    }
    if (!newPassword) {
      setNewPasswordError([FIELD_REQUIRED_ERROR])
      hasErrors = true
    }
    if (!verifyPassword) {
      setVerifyPasswordError([FIELD_REQUIRED_ERROR])
      hasErrors = true
    }
    if (isCodeNeeded && !mfaCode.trim()) {
      setMfaCodeError([FIELD_REQUIRED_ERROR])
      hasErrors = true
    }

    // Verify password input must match the new password
    if (newPassword !== verifyPassword) {
      setVerifyPasswordError([t("Passwords don't match")])
      hasErrors = true
    }

    if (!hasErrors) {
      setIsPending(true)

      try {
        await fetchPatch(
          endpoints.ME_URL,
          {
            current_password: currentPassword,
            new_password: newPassword,
            ...(isCodeNeeded && { mfa_code: mfaCode.trim() }),
          },
          { notifyAboutError: false },
        )
        setIsPending(false)
        setCurrentPassword('')
        setNewPassword('')
        setVerifyPassword('')
        setMfaCode('')
        notify(t('changed password successfully'))
        if (typeof props.onSuccess === 'function') {
          props.onSuccess()
        }
      } catch (error) {
        const errorObj = error as FailResponse

        setCurrentPasswordError(toErrorList(errorObj.responseJSON?.current_password))
        setNewPasswordError(toErrorList(errorObj.responseJSON?.new_password))
        setMfaCodeError(toErrorList(errorObj.responseJSON?.mfa_code))
        if (errorObj.responseJSON?.mfa_code) {
          setWasCodeAsked(true)
        }
        const message = getFormError(errorObj.responseJSON)
        setFormError(message)

        setIsPending(false)
        // The alert already says what went wrong
        if (!message) {
          notify(t('failed to change password'), 'error')
        }
      }
    }
  }

  function submitPasswordForm(evt: React.FormEvent<HTMLFormElement>) {
    evt.preventDefault()
    savePassword()
  }

  if (!profileStore.isLoggedIn || !isEnvStoreReady) {
    return null
  }

  return (
    <form className={styles.root} onSubmit={submitPasswordForm}>
      {formError && (
        <div className={styles.row}>
          <Alert type='error' iconName='alert'>
            {formError}
          </Alert>
        </div>
      )}

      {envStore.data.enable_custom_password_guidance_text && (
        <div
          className={classnames([styles.row, styles.guidanceText])}
          dangerouslySetInnerHTML={{
            __html: envStore.data.custom_password_localized_help_text,
          }}
        />
      )}

      <div className={styles.row}>
        <PasswordInput
          label={t('Current Password')}
          error={currentPasswordError?.join(' ')}
          value={currentPassword}
          onChange={(evt) => setCurrentPassword(evt.currentTarget.value)}
        />

        <Link className={styles.forgotLink} to={resetPasswordRoute}>
          {t('Forgot Password?')}
        </Link>
      </div>

      <div className={styles.row}>
        <PasswordInput
          label={t('New Password')}
          error={newPasswordError?.join(' ')}
          value={newPassword}
          onChange={(evt) => setNewPassword(evt.currentTarget.value)}
        />

        {envStore.isReady && envStore.data.enable_password_entropy_meter && newPassword !== '' && (
          <LazyPasswordStrength password={newPassword} />
        )}
      </div>

      <div className={styles.row}>
        <PasswordInput
          label={t('Verify Password')}
          error={verifyPasswordError?.join(' ')}
          value={verifyPassword}
          onChange={(evt) => setVerifyPassword(evt.currentTarget.value)}
        />
      </div>

      {/* Last, so the token is typed right before it is sent and has no time to expire */}
      {isCodeNeeded && (
        <div className={styles.row}>
          <MfaCodeInput
            label={t('Two-factor authentication code')}
            error={mfaCodeError?.join(' ')}
            value={mfaCode}
            onChange={(evt) => setMfaCode(evt.currentTarget.value)}
          />
        </div>
      )}

      <div className={styles.row}>
        <ButtonNew variant='filled' size='lg' type='submit' loading={isPending}>
          {t('Save Password')}
        </ButtonNew>
      </div>
    </form>
  )
}
