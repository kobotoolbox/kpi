import { Group, Stack, Text } from '@mantine/core'
import type React from 'react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ACCOUNT_ROUTES } from '#/account/routes.constants'
import { formatPlanPrice, getPlanChange } from '#/account/subscriptions/planSubscription'
import { useActivePlanSubscription } from '#/account/subscriptions/useActivePlanSubscription'
import type { CustomerAddress } from '#/api/models/customerAddress'
import type { CustomerBillingDetailsResponse } from '#/api/models/customerBillingDetailsResponse'
import type { Subscription } from '#/api/models/subscription'
import type { OrvalFetchError } from '#/api/onErrorDefaultHandler'
import { getStripeCustomerPortalRetrieveQueryKey, useStripeCustomerPortalRetrieve } from '#/api/react-query/other'
import ButtonNew from '#/components/common/ButtonNew'
import Alert from '#/components/common/alert'
import LoadingSpinner from '#/components/common/loadingSpinner'
import { formatDate } from '#/utils'

interface BillingReviewStepProps {
  orgId: string
  onClose: () => void
}

/**
 * Shows the new owner the team's plan and billing details right after they accept an ownership transfer, when the
 * sender asked for it.
 */
export default function BillingReviewStep({ orgId, onClose }: BillingReviewStepProps) {
  const params = { organization_id: orgId }
  const customerQuery = useStripeCustomerPortalRetrieve<CustomerBillingDetailsResponse | undefined, OrvalFetchError>(
    params,
    {
      query: {
        queryKey: getStripeCustomerPortalRetrieveQueryKey(params),
        select: (response) => (response.status === 200 ? response.data : undefined),
        // Every fetch opens a new Stripe portal session, and its link is short-lived, so never reuse one
        staleTime: 0,
        gcTime: 0,
        refetchOnWindowFocus: false,
        refetchOnReconnect: false,
        retry: false,
        throwOnError: () => false,
      },
    },
  )
  const planQuery = useActivePlanSubscription({ isErrorHandledInline: true })

  const [isOpeningPortal, setIsOpeningPortal] = useState(false)
  const [hasPortalFailed, setHasPortalFailed] = useState(false)
  async function openPortal() {
    setIsOpeningPortal(true)
    setHasPortalFailed(false)
    // Fetch a fresh link, in case the one we have expired while the user was reading. A failed refetch still returns
    // the old data, so check the outcome rather than the data.
    const result = await customerQuery.refetch()
    if (result.isSuccess && result.data?.url) {
      window.location.assign(result.data.url)
    } else {
      setIsOpeningPortal(false)
      setHasPortalFailed(true)
    }
  }

  if (customerQuery.isLoading || planQuery.isLoading) {
    return <LoadingSpinner />
  }

  const doneButton = <ButtonNew onClick={onClose}>{t('Done')}</ButtonNew>

  if (!customerQuery.data) {
    const [beforeLink, afterLink = ''] = t(
      "We couldn't load the team's billing details. You can review them anytime on the ##PLANS_PAGE##.",
    ).split('##PLANS_PAGE##')
    return (
      <Stack>
        <Alert type='error'>
          {beforeLink}
          <Link to={ACCOUNT_ROUTES.PLAN} onClick={onClose}>
            {t('Plans page')}
          </Link>
          {afterLink}
        </Alert>
        <Group justify='flex-end'>{doneButton}</Group>
      </Stack>
    )
  }

  const customer = customerQuery.data
  const addressLines = customer.address ? getAddressLines(customer.address) : []

  return (
    <Stack>
      {planQuery.data && <PlanSummary subscription={planQuery.data} />}
      {planQuery.isLoadingError && <Alert type='error'>{t("We couldn't load the team's plan.")}</Alert>}

      <Stack gap='md'>
        <Text size='sm' fw={500} tt='uppercase'>
          {t('Billing information')}
        </Text>
        {customer.name && <DetailRow label={t('Name')}>{customer.name}</DetailRow>}
        {customer.email && <DetailRow label={t('Email')}>{customer.email}</DetailRow>}
        {addressLines.length > 0 && (
          <DetailRow label={t('Address')}>
            {addressLines.map((line) => (
              <div key={line}>{line}</div>
            ))}
          </DetailRow>
        )}
      </Stack>

      {hasPortalFailed && <Alert type='error'>{t("We couldn't open the billing portal. Please try again.")}</Alert>}

      <Group justify='flex-end'>
        {customer.url && (
          <ButtonNew variant='light' onClick={openPortal} loading={isOpeningPortal}>
            {t('Update details')}
          </ButtonNew>
        )}
        {doneButton}
      </Group>
    </Stack>
  )
}

function PlanSummary({ subscription }: { subscription: Subscription }) {
  const item = subscription.items[0]
  const price = formatPlanPrice(item.price)
  const change = getPlanChange(subscription)
  const date = formatDate(change.date, true, 'LL')

  let changeText = t('Your next billing date is ##DATE##.')
  if (change.type === 'cancellation') {
    changeText = t('Plan ends on ##DATE##.')
  } else if (change.type === 'scheduledChange') {
    changeText = t('Plan changes on ##DATE##.')
  }

  return (
    <Stack gap='xs'>
      <Text size='lg'>{item.price.product.name}</Text>
      {price && (
        <Text size='xl' fw={600}>
          {price}
        </Text>
      )}
      <Text size='sm'>{changeText.replace('##DATE##', date)}</Text>
    </Stack>
  )
}

function DetailRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <Group justify='space-between' align='flex-start' wrap='nowrap'>
      <Text c='var(--kobo-color-text-body-secondary)'>{label}</Text>
      <Text ta='right' component='div'>
        {children}
      </Text>
    </Group>
  )
}

/** E.g. ["120 Some Street", "Barrie ON L4M 2G2 CA"], skipping whatever Stripe doesn't have */
function getAddressLines(address: CustomerAddress) {
  const locality = [address.city, address.state, address.postal_code, address.country].filter(Boolean).join(' ')
  return [address.line1, address.line2, locality].filter((line): line is string => Boolean(line))
}
