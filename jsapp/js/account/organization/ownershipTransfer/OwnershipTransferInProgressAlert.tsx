import React from 'react'
import Alert from '#/components/common/alert'

interface OwnershipTransferInProgressAlertProps {
  /** Whether the user is the new owner, rather than the previous one */
  isRecipient: boolean
  teamName: string
  /** The previous owner for the recipient, the new owner for the sender */
  otherUsername: string
  onClose: () => void
}

/**
 * Tells the new or the previous owner that the team's projects are still moving to the new owner.
 */
export default function OwnershipTransferInProgressAlert({
  isRecipient,
  teamName,
  otherUsername,
  onClose,
}: OwnershipTransferInProgressAlertProps) {
  const message = isRecipient
    ? t(
        "You are now the owner of ##TEAM_NAME##. The team's projects are being transferred to you from ##USERNAME##. " +
          'This could take from hours to days, depending on the number of team projects.',
      )
    : t(
        'Ownership of ##TEAM_NAME## has been transferred to ##USERNAME##. You are now an admin of the team. The ' +
          "team's projects are being transferred to the new owner. This could take from hours to days, depending on " +
          'the number of team projects.',
      )

  return (
    <div>
      <Alert
        type='info'
        mt='md'
        ml='md'
        mr='md'
        iconName='information'
        withCloseButton
        closeButtonLabel={t('Dismiss banner')}
        onClose={onClose}
      >
        {message.replace('##TEAM_NAME##', teamName).replace('##USERNAME##', otherUsername)}
      </Alert>
    </div>
  )
}
