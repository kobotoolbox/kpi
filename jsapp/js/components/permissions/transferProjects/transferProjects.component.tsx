import React, { useMemo, useState } from 'react'
import { UsageLimitTypes } from '#/account/stripe.types'
import { useOrganizationsServiceUsageSummary } from '#/account/usage/useOrganizationsServiceUsageSummary'
import TextInput from '#/components/common/TextInput'
import Button from '#/components/common/button'
import InlineMessage from '#/components/common/inlineMessage'
import KoboModal from '#/components/modals/koboModal'
import KoboModalFooter from '#/components/modals/koboModalFooter'
import KoboModalHeader from '#/components/modals/koboModalHeader'
import type { AssetResponse } from '#/dataInterface'
import envStore from '#/envStore'
import profileStore from '#/stores/profile'
import { getSupportUrl } from '#/supportUrls'
import { TransferStatuses, cancelInvite, sendInvite } from './transferProjects.api'
import styles from './transferProjects.module.scss'

interface TransferProjectsProps {
  asset: AssetResponse
}

interface TransferProjectsState {
  isModalOpen: boolean
  invitedUserName: string | null
  usernameInput: string
  usernameError: boolean | string
  inviteStatus: TransferStatuses | null
  inviteUrl: string | null
  submitPending: boolean
}

/**
 * Inline component to start the project transfer process.
 * Also houses the modal for the transfer process.
 */
export default function TransferProjects(props: TransferProjectsProps) {
  const [transfer, setTransfer] = useState<TransferProjectsState>({
    isModalOpen: false,
    invitedUserName: props.asset.project_ownership ? props.asset.project_ownership.recipient : null,
    usernameInput: '',
    usernameError: false,
    inviteStatus: props.asset.project_ownership ? props.asset.project_ownership.status : null,
    inviteUrl: props.asset.project_ownership ? props.asset.project_ownership.invite : null,
    submitPending: false,
  })

  const { data: serviceUsageData } = useOrganizationsServiceUsageSummary()

  const isTransferBlocked = useMemo(
    () =>
      envStore.data.usage_limit_enforcement &&
      (serviceUsageData?.status !== 200 ||
        serviceUsageData.data.limitExceedList.includes(UsageLimitTypes.STORAGE) ||
        serviceUsageData.data.limitExceedList.includes(UsageLimitTypes.SUBMISSION)),
    [serviceUsageData],
  )

  const updateUsername = (newUsername: string) => {
    setTransfer((prev) => {
      return {
        ...prev,
        usernameInput: newUsername,
        usernameError: false,
      }
    })
  }

  const toggleModal = () => {
    setTransfer((prev) => {
      return {
        ...prev,
        isModalOpen: !prev.isModalOpen,
        usernameInput: '',
      }
    })
  }

  function submitInvite(username: string) {
    if (username === profileStore.currentAccount.username) {
      setTransfer((prev) => {
        return {
          ...prev,
          usernameError: t('Cannot transfer a project to the same account.'),
        }
      })

      return
    }

    if (username !== '') {
      setTransfer((prev) => {
        return { ...prev, usernameError: false, submitPending: true }
      })
      sendInvite(username, props.asset.uid)
        .then((data) => {
          setTransfer((prev) => {
            return {
              ...prev,
              invitedUserName: username,
              inviteStatus: data.status,
              inviteUrl: data.url,
              isModalOpen: false,
              usernameInput: '',
              submitPending: false,
            }
          })
        })
        .catch((err) => {
          setTransfer((prev) => {
            return {
              ...prev,
              usernameError: err.status === 400 ? t('User not found. Please try again.') : prev.usernameError,
              submitPending: false,
            }
          })
        })
    } else {
      setTransfer((prev) => {
        return { ...prev, usernameError: t('Please enter a user name.') }
      })
    }
  }

  function cancelCurrentInvite() {
    if (transfer.inviteUrl) {
      cancelInvite(transfer.inviteUrl).then((data) => {
        if (data) {
          setTransfer((prev) => {
            return {
              ...prev,
              inviteStatus: data.status,
              invitedUserName: null,
            }
          })
        }
      })
    }
  }

  if (props.asset.owner__username === profileStore.currentAccount.username) {
    return (
      <div className={styles.root}>
        <div className={styles.bar}>
          <div className={styles.description}>
            <strong>{t('Transfer project ownership')}</strong>
            <div className={styles.copy}>
              {transfer.inviteStatus === TransferStatuses.Pending ? (
                <div
                  dangerouslySetInnerHTML={{
                    __html: t(
                      'Your transfer request is pending until ##username## has accepted or declined it.',
                    ).replace(
                      '##username##',
                      `<strong>${transfer.invitedUserName ? transfer.invitedUserName : ''}</strong>`,
                    ),
                  }}
                />
              ) : (
                <span>
                  {t(
                    'Transfer ownership of this project to another user. All submissions, data storage, and transcription and translation usage for this project will be transferred to the new project owner.',
                  )}
                  {getSupportUrl('projectOwnershipTransfer') && (
                    <>
                      &nbsp;
                      <a href={getSupportUrl('projectOwnershipTransfer')} target='_blank'>
                        {t('Learn more →')}
                      </a>
                    </>
                  )}
                </span>
              )}
            </div>
          </div>

          {transfer.inviteStatus === TransferStatuses.Pending && (
            <Button
              className={styles.transferButton}
              label={t('Cancel transfer')}
              isFullWidth
              onClick={cancelCurrentInvite}
              type='secondary-danger'
              size='l'
            />
          )}

          {transfer.inviteStatus !== TransferStatuses.Pending && (
            <Button
              className={styles.transferButton}
              label={t('Transfer')}
              isFullWidth
              onClick={toggleModal}
              isDisabled={isTransferBlocked}
              tooltip={
                isTransferBlocked
                  ? t('Transfer is not allowed when current owner is over their usage limit.')
                  : undefined
              }
              tooltipPosition='right'
              type='secondary'
              size='l'
            />
          )}
        </div>

        <KoboModal isOpen={transfer.isModalOpen} onRequestClose={toggleModal} size='medium'>
          <KoboModalHeader onRequestCloseByX={toggleModal} headerColor='white'>
            {t('Transfer ownership')}
          </KoboModalHeader>
          {/* Auto comeplete off as the feild will be filled by your own username
          which is who you definitely don’t want to use here */}
          <form autoComplete='off' className={styles.form}>
            <section className={styles.modalBody}>
              <p>
                {t('This action will transfer ownership of ##username## to another user').replace(
                  '##username##',
                  props.asset.name,
                )}
              </p>
              <p>
                {t(
                  'When you transfer ownership of the project to another user, all of the submissions, data storage, and transcription and translation usage for the project will be transferred to the new project owner.',
                )}
              </p>
              <p>
                {t(
                  'The new project owner will receive an email request to accept the transfer. You will be notified when the transfer is accepted or declined.',
                )}
              </p>

              <InlineMessage
                type='error'
                icon='warning'
                message={
                  <div>
                    {t('You will be the owner of the project until the transfer is accepted.')}
                    <br />
                    <strong>{t('Once the transfer is accepted, you will not be able to undo this action.')}</strong>
                    {getSupportUrl('projectOwnershipTransfer') && (
                      <>
                        &nbsp;
                        <a href={getSupportUrl('projectOwnershipTransfer')} target='_blank'>
                          {t('Learn more')}
                        </a>
                      </>
                    )}
                  </div>
                }
              />

              {/* Unused element to prevent firefox autocomplete suggestions on username field */}
              <input type='text' style={{ display: 'none' }} />
              <div>
                <TextInput
                  label={t('To complete the transfer, enter the username of the new project owner')}
                  value={transfer.usernameInput}
                  placeholder={t('Enter username here')}
                  required
                  error={transfer.usernameError}
                  onChange={(evt) => updateUsername(evt.currentTarget.value)}
                />
              </div>
            </section>

            <KoboModalFooter alignment='end'>
              <Button label={t('Cancel')} onClick={toggleModal} type='secondary' size='m' />
              <Button
                label={t('Transfer project')}
                onClick={(evt: React.FormEvent<HTMLFormElement>) => {
                  evt.preventDefault()
                  submitInvite(transfer.usernameInput)
                }}
                isPending={transfer.submitPending}
                type='primary'
                size='m'
                isSubmit
              />
            </KoboModalFooter>
          </form>
        </KoboModal>
      </div>
    )
  } else {
    return null
  }
}
