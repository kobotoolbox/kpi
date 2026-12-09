import { FocusTrap, Group, Stack, Text } from '@mantine/core'
import type React from 'react'
import { ServerError } from '#/api/ServerError'
import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import type { OrvalFetchError } from '#/api/onErrorDefaultHandler'
import {
  getOrganizationsOwnershipTransfersRetrieveQueryKey,
  useOrganizationsOwnershipTransfersAcceptPartialUpdate,
  useOrganizationsOwnershipTransfersDeclinePartialUpdate,
  useOrganizationsOwnershipTransfersRetrieve,
} from '#/api/react-query/user-team-organization-usage'
import { useLogoutAndReload } from '#/auth/useLogout'
import ButtonNew from '#/components/common/ButtonNew'
import ModalNew from '#/components/common/ModalNew'
import Alert from '#/components/common/alert'
import LoadingSpinner from '#/components/common/loadingSpinner'
import envStore from '#/envStore'
import { useProfile } from '#/stores/useProfile'
import { notify } from '#/utils'
import BillingReviewStep from './BillingReviewStep'
import { getOwnershipTransferModalState } from './ownershipTransferModalState'

const getErrorStatus = (error: OrvalFetchError | null) => (error instanceof ServerError ? error.response.status : null)

interface OwnershipTransferModalProps {
  orgId: string
  transferUid: string
  opened: boolean
  onClose: () => void
}

/**
 * Lets the recipient of an organization ownership transfer request accept or decline it. Parent component is
 * responsible for knowing which transfer to display and when.
 */
export default function OwnershipTransferModal({ orgId, transferUid, opened, onClose }: OwnershipTransferModalProps) {
  const ownershipTransferQuery = useOrganizationsOwnershipTransfersRetrieve<
    OrganizationOwnershipTransfer | undefined,
    OrvalFetchError
  >(orgId, transferUid, {
    query: {
      queryKey: getOrganizationsOwnershipTransfersRetrieveQueryKey(orgId, transferUid),
      select: (response) => (response.status === 200 ? response.data : undefined),
      enabled: opened,
      retry: false,
      // We handle errors in component, so skip default toast
      throwOnError: () => false,
    },
  })

  const acceptMutation = useOrganizationsOwnershipTransfersAcceptPartialUpdate<OrvalFetchError>({
    mutation: { onError: () => null },
  })
  const declineMutation = useOrganizationsOwnershipTransfersDeclinePartialUpdate<OrvalFetchError>({
    mutation: { onError: () => null },
  })

  const isResponding = acceptMutation.isPending || declineMutation.isPending
  // Mutations stay successful until reset on close, so this keeps the content steady while the modal fades out, even
  // if the transfer gets refetched with its new status meanwhile.
  const hasResponded = isResponding || acceptMutation.isSuccess || declineMutation.isSuccess
  const responseError = acceptMutation.error ?? declineMutation.error
  const isBillingReviewRequested = Boolean(
    ownershipTransferQuery.data?.billing_review_requested && envStore.data.stripe_public_key,
  )

  function handleAccept() {
    declineMutation.reset()
    acceptMutation.mutate(
      { uidOrganization: orgId, uid: transferUid },
      {
        onSuccess: () => {
          notify(t('Ownership transfer accepted'))
          if (!isBillingReviewRequested) {
            onClose()
          }
        },
      },
    )
  }

  function handleDecline() {
    acceptMutation.reset()
    declineMutation.mutate(
      { uidOrganization: orgId, uid: transferUid },
      {
        onSuccess: () => {
          notify(t('Ownership transfer declined'))
          onClose()
        },
      },
    )
  }

  const { logOut, isPending: isLoggingOut, error: logOutError } = useLogoutAndReload({ returnHere: true })

  // TODO: DEV-1868 read this from `useAuthStatus` once the auth redesign flag is gone - with it off, that query never runs
  const profile = useProfile()

  const state = getOwnershipTransferModalState({
    isLoading: ownershipTransferQuery.isLoading,
    isLoadingError: ownershipTransferQuery.isLoadingError,
    fetchErrorStatus: getErrorStatus(ownershipTransferQuery.error),
    transferStatus: ownershipTransferQuery.data?.status,
    isSender:
      ownershipTransferQuery.data !== undefined &&
      ownershipTransferQuery.data.sender === profile.currentLoggedAccount?.username,
    hasResponded,
    responseErrorStatus: getErrorStatus(responseError),
    isAccepted: acceptMutation.isSuccess,
    isBillingReviewRequested,
  })

  let title: React.ReactNode = t('Accept ownership transfer')
  let content: React.ReactNode = null

  if (state === 'loading') {
    content = <LoadingSpinner />
  } else if (state === 'billingReview') {
    title = t('Billing details')
    content = <BillingReviewStep orgId={orgId} onClose={onClose} />
  }
  // Offer to sign out in case it's the wrong account
  else if (state === 'inaccessible') {
    title = t('Ownership transfer request not found')
    content = (
      <Stack>
        <Alert type='error'>
          {t(
            "We couldn't find this ownership transfer request. Make sure you're signed in to the account it was sent " +
              'to.',
          )}
        </Alert>
        {logOutError && <Alert type='error'>{logOutError}</Alert>}
        <Group justify='flex-end'>
          <ButtonNew variant='light' onClick={onClose}>
            {t('Cancel')}
          </ButtonNew>
          <ButtonNew onClick={logOut} loading={isLoggingOut}>
            {t('Sign out')}
          </ButtonNew>
        </Group>
      </Stack>
    )
  } else if (state === 'loadFailed') {
    title = t('Unable to load ownership transfer request')
    content = (
      <Stack>
        <Alert type='error'>{t('Something went wrong. Please try again.')}</Alert>
        <Group justify='flex-end'>
          <ButtonNew variant='light' onClick={onClose}>
            {t('Cancel')}
          </ButtonNew>
          <ButtonNew onClick={() => ownershipTransferQuery.refetch()}>{t('Retry')}</ButtonNew>
        </Group>
      </Stack>
    )
  } else if (state === 'unavailable') {
    title = t('Ownership transfer request unavailable')
    content = (
      <Stack>
        <Alert type='error'>{t('This ownership transfer request is no longer available.')}</Alert>
        <Group justify='flex-end'>
          <ButtonNew onClick={onClose}>{t('Close')}</ButtonNew>
        </Group>
      </Stack>
    )
  }
  // The data check is just for the type checker.
  else if (state === 'sentByCurrentUser' && ownershipTransferQuery.data) {
    title = t('Ownership transfer request')
    content = (
      <Stack>
        <Text>
          {t('You sent this request to ##RECIPIENT##. Only they can accept or decline it.').replace(
            '##RECIPIENT##',
            ownershipTransferQuery.data.recipient,
          )}
        </Text>
        {logOutError && <Alert type='error'>{logOutError}</Alert>}
        <Group justify='flex-end'>
          <ButtonNew variant='light' onClick={logOut} loading={isLoggingOut}>
            {t('Sign out')}
          </ButtonNew>
          <ButtonNew onClick={onClose}>{t('Close')}</ButtonNew>
        </Group>
      </Stack>
    )
  } else if (state === 'pending' && ownershipTransferQuery.data) {
    const [beforeTeamName, afterTeamName = ''] = t(
      '##USERNAME## (##EMAIL##) has requested to transfer ownership of ##TEAM_NAME## to you.',
    )
      .replace('##USERNAME##', ownershipTransferQuery.data.sender)
      .replace('##EMAIL##', ownershipTransferQuery.data.sender_email)
      .split('##TEAM_NAME##')
    content = (
      <Stack>
        <Text>
          {beforeTeamName}
          <Text span fw={600}>
            {ownershipTransferQuery.data.organization_name}
          </Text>
          {afterTeamName}
        </Text>

        <Text>
          {t(
            "When you accept, you will become the team's owner, including its current plan and billing. All of the " +
              "team's projects will be transferred to you.",
          )}
        </Text>

        <Text fw={600}>
          {t(
            'Once you accept, the transfer could take from hours to days to complete, depending on the number of ' +
              'team projects.',
          )}
        </Text>

        <Alert type='info' iconName='information'>
          {t(
            "Note: The current owner will become an admin of the team. You can change their role in the team's " +
              'member settings.',
          )}
        </Alert>

        {/* Any other failure is most likely a network or server issue, and the transfer can still go through */}
        {responseError && <Alert type='error'>{t('Something went wrong. Please try again.')}</Alert>}

        <Group justify='flex-end'>
          <ButtonNew
            variant='light'
            onClick={handleDecline}
            loading={declineMutation.isPending}
            disabled={acceptMutation.isPending}
          >
            {t('Decline')}
          </ButtonNew>
          <ButtonNew onClick={handleAccept} loading={acceptMutation.isPending} disabled={declineMutation.isPending}>
            {t('Accept transfer')}
          </ButtonNew>
        </Group>
      </Stack>
    )
  }

  return (
    <ModalNew
      size='lg'
      opened={opened && content !== null}
      onClose={onClose}
      title={title}
      // Prevent closing while the response is being processed
      withCloseButton={!isResponding}
      closeOnEscape={!isResponding}
      closeOnClickOutside={!isResponding}
      // Reset once fully closed, so the next opening doesn't show a stale error
      onExitTransitionEnd={() => {
        acceptMutation.reset()
        declineMutation.reset()
      }}
    >
      <FocusTrap.InitialFocus />
      {content}
    </ModalNew>
  )
}
