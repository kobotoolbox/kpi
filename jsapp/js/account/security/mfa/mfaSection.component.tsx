import { Switch } from '@mantine/core'
import cx from 'classnames'
import { useState } from 'react'
import securityStyles from '#/account/security/securityRoute.module.scss'
import Button from '#/components/common/button'
import Tooltip from '#/components/common/tooltip'
import envStore from '#/envStore'
import profileStore from '#/stores/profile'
import { formatTime } from '#/utils'
import MfaModal, { type MfaModalJob } from './MfaModal'
import { useMfaActivate, useMfaStatus } from './mfa.api'
import styles from './mfaSection.module.scss'

export default function MfaSection() {
  const { data: mfaStatus } = useMfaStatus()
  const activate = useMfaActivate()
  /** `null` while closed */
  const [openModal, setOpenModal] = useState<MfaModalJob | null>(null)

  const isMfaActive = mfaStatus?.isActive ?? false

  const isSuperuserMfaLocked =
    envStore.data.superuser_auth_enforcement &&
    'is_superuser' in profileStore.currentAccount &&
    profileStore.currentAccount.is_superuser

  const isDisabled = isSuperuserMfaLocked && isMfaActive

  function onToggleChange(isActive: boolean) {
    if (isActive) {
      // The switch stays off until a token is confirmed, which is the modal's job
      activate.mutate(undefined, { onSuccess: ({ qrCodeUrl }) => setOpenModal({ modalType: 'activate', qrCodeUrl }) })
    } else {
      setOpenModal({ modalType: 'deactivate' })
    }
  }

  const toggle = (
    <div className={styles.options}>
      <Switch
        label={isMfaActive ? t('Enabled') : t('Disabled')}
        checked={isMfaActive}
        onChange={(event) => onToggleChange(event.currentTarget.checked)}
        disabled={isDisabled}
      />
    </div>
  )

  if (!envStore.data.mfa_enabled) {
    return null
  }

  return (
    <section className={securityStyles.securitySection}>
      <div className={securityStyles.securitySectionTitle}>
        <h2 className={securityStyles.securitySectionTitleText}>{t('Two-factor authentication')}</h2>
      </div>

      <div className={cx(securityStyles.securitySectionBody, styles.body)}>
        <div>
          <p className={styles.mfaDescription}>
            {t(
              'Two-factor authentication (2FA) verifies your identity using an authenticator application in addition to your usual password. ' +
                'We recommend enabling two-factor authentication for an additional layer of protection.',
            )}
          </p>

          {isMfaActive && (
            <div className={styles.mfaOptions}>
              <div className={styles.mfaOptionsRow}>
                <h3 className={styles.mfaOptionsLabel}>{t('Authenticator app')}</h3>

                {mfaStatus?.dateCreated && <div>{formatTime(mfaStatus.dateCreated)}</div>}

                <Button
                  type='primary'
                  label={t('Reconfigure')}
                  size='m'
                  onClick={() => setOpenModal({ modalType: 'reconfigure' })}
                />
              </div>

              <div className={styles.mfaOptionsRow}>
                <h3 className={styles.mfaOptionsLabel}>{t('Recovery codes')}</h3>

                <Button
                  type='primary'
                  label={t('Generate new')}
                  size='m'
                  onClick={() => setOpenModal({ modalType: 'regenerate' })}
                />
              </div>
            </div>
          )}
        </div>
      </div>

      {isDisabled ? (
        <Tooltip
          text={t('Superusers cannot deactivate their MFA')}
          ariaLabel={t('MFA restriction explanation')}
          alignment='right'
        >
          {toggle}
        </Tooltip>
      ) : (
        toggle
      )}

      {/* Mounted only while open, so every opening starts on its first step */}
      {openModal && <MfaModal {...openModal} onClose={() => setOpenModal(null)} />}
    </section>
  )
}
