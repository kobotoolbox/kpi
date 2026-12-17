import { getStripeSubscriptionsListQueryKey, useStripeSubscriptionsList } from '#/api/react-query/other'
import { getActivePlanSubscription } from './planSubscription'

interface UseActivePlanSubscriptionOptions {
  enabled?: boolean
  /** Skip the default error toast, for consumers that show the failure themselves */
  isErrorHandledInline?: boolean
}

/**
 * The subscription to the user's current plan, `null` on the free plan. The endpoint returns the subscriptions of the
 * team the user belongs to, whatever their role in it.
 */
export function useActivePlanSubscription({
  enabled = true,
  isErrorHandledInline = false,
}: UseActivePlanSubscriptionOptions = {}) {
  return useStripeSubscriptionsList(undefined, {
    query: {
      queryKey: getStripeSubscriptionsListQueryKey(),
      select: (response) => (response.status === 200 ? getActivePlanSubscription(response.data.results) : undefined),
      enabled,
      ...(isErrorHandledInline && { throwOnError: () => false }),
    },
  })
}
