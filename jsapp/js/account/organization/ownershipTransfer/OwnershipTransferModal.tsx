import { FocusTrap, Group, Stack, Text } from '@mantine/core'
import type React from 'react'
import { ServerError } from '#/api/ServerError'
import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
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
import { notify } from '#/utils'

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

  // Covers background refetches too (e.g. on window focus), so we notice if the transfer disappears meanwhile.
  const fetchErrorStatus = getErrorStatus(ownershipTransferQuery.error)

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
  const responseErrorStatus = getErrorStatus(responseError)
  // The backend won't let this transfer go through anymore: validation failed (e.g. no longer pending, or the sender
  // is no longer the owner), or the transfer is gone. The transfer status doesn't always reflect that.
  const isTransferRejected = responseErrorStatus === 400 || responseErrorStatus === 404

  function handleAccept() {
    declineMutation.reset()
    acceptMutation.mutate(
      { uidOrganization: orgId, uid: transferUid },
      {
        onSuccess: () => {
          notify(t('Ownership transfer accepted'))
          onClose()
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

  // This user can't reach the transfer: the API won't return it (wrong account, deleted, bad link…), or refused the
  // response (the sender gets a 403).
  const isInaccessible = fetchErrorStatus === 403 || fetchErrorStatus === 404 || responseErrorStatus === 403
  // Loading failed for some other reason (network, server), so it may work on retry. Only the first fetch counts, so a
  // failed background refetch doesn't replace good data.
  const isLoadFailed = ownershipTransferQuery.isLoadingError && !isInaccessible
  // Can't respond anymore: the transfer wasn't pending when loaded, or the backend rejected the response.
  const isUnavailable =
    !hasResponded &&
    (ownershipTransferQuery.data?.status !== OrganizationOwnershipTransferStatusEnum.pending || isTransferRejected)

  let title: React.ReactNode = null
  let content: React.ReactNode = null

  // Loading the transfer.
  if (ownershipTransferQuery.isLoading) {
    content = <LoadingSpinner />
  }
  // Inaccessible, offer to sign out in case it's the wrong account.
  else if (isInaccessible) {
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
  }
  // Loading failed, offer to retry.
  else if (isLoadFailed) {
    title = t('Unable to load ownership transfer request')
    content = (
      <Stack>
        <Alert type='error'>{t('Something went wrong. Please try again.')}</Alert>
        <Group justify='flex-end'>
          <ButtonNew variant='light' onClick={onClose}>
            {t('Cancel')}
          </ButtonNew>
          <ButtonNew onClick={() => ownershipTransferQuery.refetch()} loading={ownershipTransferQuery.isFetching}>
            {t('Retry')}
          </ButtonNew>
        </Group>
      </Stack>
    )
  }
  // No longer available.
  else if (ownershipTransferQuery.data && isUnavailable) {
    title = t('Ownership transfer request unavailable')
    content = <Alert type='error'>{t('This ownership transfer request is no longer available.')}</Alert>
  }
  // Pending, so the user can respond.
  else if (ownershipTransferQuery.data) {
    title = t('Accept ##TEAM_NAME## ownership transfer').replace(
      '##TEAM_NAME##',
      ownershipTransferQuery.data.organization_name,
    )
    content = (
      <Stack>
        <Text>
          {t(
            'When you accept, you will become the owner of ##TEAM_NAME##, including its current plan and billing. All ' +
              "of the team's projects will be transferred to you.",
          ).replace('##TEAM_NAME##', ownershipTransferQuery.data.organization_name)}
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

        {/* Not a status handled above, so most likely a network or server issue, and the transfer can still go through */}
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
