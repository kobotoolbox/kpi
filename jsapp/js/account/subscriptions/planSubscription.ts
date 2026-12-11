import type { PriceWithProduct } from '#/api/models/priceWithProduct'
import type { Subscription } from '#/api/models/subscription'
import { SubscriptionScheduleStatusEnum } from '#/api/models/subscriptionScheduleStatusEnum'
import { ACTIVE_STRIPE_STATUSES } from '#/constants'
import { convertUnixTimestampToUtc } from '#/utils'

/** The subscription to the user's current plan, as opposed to add-ons, or `null` if they're on the free plan. */
export function getActivePlanSubscription(subscriptions: Subscription[]): Subscription | null {
  return (
    subscriptions.find(
      (subscription) =>
        ACTIVE_STRIPE_STATUSES.includes(subscription.status) &&
        subscription.items[0]?.price.product.metadata.product_type === 'plan',
    ) ?? null
  )
}

export type PlanChange =
  | { type: 'renewal'; date: string }
  | { type: 'cancellation'; date: string }
  /** Moving to another price at `date`: another plan, or the same plan billed at another interval. */
  | { type: 'scheduledChange'; date: string; nextPriceId: string }

/** What happens to the plan at the end of the current period. Dates are UTC ISO strings. */
export function getPlanChange(subscription: Subscription): PlanChange {
  if (subscription.cancel_at) {
    return { type: 'cancellation', date: subscription.cancel_at }
  }

  const phases = subscription.schedule?.phases
  const nextPriceId = phases?.[1]?.items[0]?.price
  if (
    subscription.schedule?.status === SubscriptionScheduleStatusEnum.active &&
    phases &&
    nextPriceId &&
    nextPriceId !== subscription.items[0]?.price.id
  ) {
    return { type: 'scheduledChange', date: convertUnixTimestampToUtc(phases[0].end_date), nextPriceId }
  }

  return { type: 'renewal', date: subscription.current_period_end }
}

/**
 * E.g. "289.00 USD per month". Returns `null` when Stripe has no whole-cent amount for the price. Intervals other than
 * a single month or year leave the interval out rather than misstate it.
 */
export function formatPlanPrice(price: PriceWithProduct): string | null {
  const { unit_amount, currency, recurring } = price
  if (unit_amount === null || unit_amount === undefined) {
    return null
  }

  const amount = (unit_amount / 100).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })

  let template = t('##AMOUNT## ##CURRENCY##')
  if (recurring?.interval_count === 1 && recurring.interval === 'month') {
    template = t('##AMOUNT## ##CURRENCY## per month')
  } else if (recurring?.interval_count === 1 && recurring.interval === 'year') {
    template = t('##AMOUNT## ##CURRENCY## per year')
  }

  return template.replace('##AMOUNT##', amount).replace('##CURRENCY##', currency.toUpperCase())
}
