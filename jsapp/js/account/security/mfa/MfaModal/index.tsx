import { observer } from 'mobx-react-lite'
import { useState } from 'react'
import {
  useHasUsablePassword,
  useMfaActivate,
  useMfaConfirmCode,
  useMfaDeactivate,
  useMfaRecoveryCodes,
  useMfaRegenerateCodes,
} from '#/account/security/mfa/mfa.api'
import { type CredentialField, CredentialRejection } from '#/account/security/reauthentication/reauthentication.api'
import ModalNew from '#/components/common/ModalNew'
import envStore from '#/envStore'
import profileStore from '#/stores/profile'
import { downloadUrl } from '#/utils'
import MfaDisclaimerStep from './MfaDisclaimerStep'
import MfaRecoveryCodesStep from './MfaRecoveryCodesStep'
import MfaSetupStep, { type MfaSetupValues } from './MfaSetupStep'
import MfaTokenHelpStep from './MfaTokenHelpStep'
import MfaTokenStep from './MfaTokenStep'

type MfaStep = 'disclaimer' | 'recoveryCodes' | 'setup' | 'token' | 'tokenHelp'

/** Which job the modal is doing, set by whoever opened it */
export type MfaModalJob =
  | {
      modalType: 'activate'
      /** From {@link useMfaActivate} */
      qrCodeUrl: string
    }
  | { modalType: 'deactivate' | 'reconfigure' | 'regenerate' }

type MfaModalProps = MfaModalJob & { onClose: () => void }

const FIRST_STEPS: Record<MfaModalJob['modalType'], MfaStep> = {
  activate: 'setup',
  deactivate: 'token',
  reconfigure: 'disclaimer',
  regenerate: 'disclaimer',
}

/** `envStore` supplies the code length and help text, hence the `observer` export. */
function MfaModal(props: MfaModalProps) {
  const { modalType, onClose } = props
  const [step, setStep] = useState<MfaStep>(FIRST_STEPS[modalType])
  const [errors, setErrors] = useState<Partial<Record<CredentialField, string>>>({})

  // allauth wants a recent password before 2FA goes on. Always asked: the backend timeout is configurable, so we can't
  // tell if an earlier reauthentication still counts. SSO-only accounts have none, and allauth doesn't ask them
  const isPasswordNeeded = useHasUsablePassword() !== false
  const activate = useMfaActivate()
  const confirmCode = useMfaConfirmCode()
  const deactivate = useMfaDeactivate()
  const recoveryCodes = useMfaRecoveryCodes()
  const regenerateCodes = useMfaRegenerateCodes()

  const isPending = [activate, confirmCode, deactivate, recoveryCodes, regenerateCodes].some(
    (mutation) => mutation.isPending,
  )
  /** 2FA is on, but the codes may still need reading */
  const isActivated = confirmCode.isSuccess
  // Reconfiguring gets its QR code only after deactivating
  const qrCodeUrl = activate.data?.qrCodeUrl ?? (props.modalType === 'activate' ? props.qrCodeUrl : '')
  const codes = recoveryCodes.data ?? regenerateCodes.data ?? []

  const showCodes = () => setStep('recoveryCodes')

  /** A refused credential shows by its field; anything else is left to the usual error toast. */
  function onCredentialRejected(error: Error) {
    if (error instanceof CredentialRejection && error.field) {
      setErrors({ [error.field]: error.message })
    }
  }

  /** The password goes with the code, so neither expires while the other is typed */
  function confirmSetup({ code, password }: MfaSetupValues) {
    setErrors({})
    // A retry after the codes failed to load must not turn 2FA on again
    if (isActivated) {
      recoveryCodes.mutate({ code }, { onSuccess: showCodes, onError: onCredentialRejected })
      return
    }
    confirmCode.mutate(
      { code, password: isPasswordNeeded ? password : undefined },
      {
        onSuccess: () =>
          recoveryCodes.mutate(
            {},
            {
              onSuccess: showCodes,
              onError: () =>
                setErrors({
                  code: t('Two-factor authentication is on. Enter a new token to see your recovery codes.'),
                }),
            },
          ),
        onError: onCredentialRejected,
      },
    )
  }

  function submitToken(code: string) {
    setErrors({})
    if (modalType === 'regenerate') {
      regenerateCodes.mutate({ code }, { onSuccess: showCodes, onError: onCredentialRejected })
      return
    }
    deactivate.mutate(
      { code },
      {
        onSuccess: () => {
          // Reconfiguring is a deactivation plus a fresh setup, so the modal walks on to the new QR code itself
          if (modalType === 'reconfigure') {
            activate.mutate(undefined, { onSuccess: () => setStep('setup') })
          } else {
            onClose()
          }
        },
        onError: onCredentialRejected,
      },
    )
  }

  function downloadCodes() {
    const date = new Date().toJSON().slice(0, 10).replace(/-/g, '') // yyyymmdd
    const file = new Blob(codes.map((code) => code + '\n'))
    downloadUrl(URL.createObjectURL(file), `backups_${profileStore.currentAccount.username}_${date}.txt`)
  }

  function renderStep() {
    switch (step) {
      case 'setup':
        return (
          <MfaSetupStep
            // Activation spends the code, so a retry starts from an empty form
            key={String(isActivated)}
            qrCodeUrl={qrCodeUrl}
            codeLength={envStore.data.mfa_code_length}
            // A retry after activation reauthenticates with the token alone
            isPasswordNeeded={isPasswordNeeded && !isActivated}
            errors={errors}
            isPending={isPending}
            onSubmit={confirmSetup}
          />
        )
      case 'recoveryCodes':
        return <MfaRecoveryCodesStep codes={codes} onDownload={downloadCodes} onDone={onClose} />
      case 'disclaimer':
        return <MfaDisclaimerStep isRegenerating={modalType === 'regenerate'} onNext={() => setStep('token')} />
      case 'token':
        return (
          <MfaTokenStep
            codeLength={envStore.data.mfa_code_length}
            isRegenerating={modalType === 'regenerate'}
            errors={errors}
            isPending={isPending}
            onSubmit={submitToken}
            onShowHelp={() => setStep('tokenHelp')}
          />
        )
      case 'tokenHelp':
        return (
          <MfaTokenHelpStep
            helpText={envStore.data.mfa_localized_help_text}
            onBack={() => setStep('token')}
            onClose={onClose}
          />
        )
    }
  }

  return (
    <ModalNew
      opened
      onClose={onClose}
      title={t('Two-factor authentication')}
      // A stray click or Esc would throw away a half-done setup
      closeOnClickOutside={false}
      closeOnEscape={false}
      // Codes show only once, so only "I saved my codes" closes this step
      withCloseButton={step !== 'recoveryCodes'}
    >
      {renderStep()}
    </ModalNew>
  )
}

export default observer(MfaModal)
