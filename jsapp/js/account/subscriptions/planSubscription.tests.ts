import * as chai from 'chai'
import type { Subscription } from '#/api/models/subscription'
import type { SubscriptionItem } from '#/api/models/subscriptionItem'
import { SubscriptionScheduleStatusEnum } from '#/api/models/subscriptionScheduleStatusEnum'
import { SubscriptionStatusEnum } from '#/api/models/subscriptionStatusEnum'
import { getStripeSubscriptionsRetrieveResponseMock } from '#/api/react-query/other/msw'
import { formatPlanPrice, getActivePlanSubscription, getPlanChange } from './planSubscription'

const item = (
  overrides: { productType?: string; unitAmount?: number | null } = {},
  priceOverrides: Partial<SubscriptionItem['price']> = {},
): SubscriptionItem => ({
  id: 'si_teams',
  price: {
    id: 'price_teams_monthly',
    currency: 'usd',
    type: 'recurring',
    recurring: { interval: 'month', interval_count: 1, usage_type: 'licensed' },
    unit_amount: overrides.unitAmount === undefined ? 28900 : overrides.unitAmount,
    human_readable_price: '$289.00 USD/month',
    active: true,
    product: {
      id: 'prod_teams',
      name: 'Teams',
      type: 'service',
      metadata: { product_type: overrides.productType ?? 'plan' },
    },
    ...priceOverrides,
  },
})

const subscription = (overrides: Partial<Subscription> = {}): Subscription =>
  getStripeSubscriptionsRetrieveResponseMock({
    id: 'sub_teams',
    status: SubscriptionStatusEnum.active,
    items: [item()],
    schedule: null,
    cancel_at: null,
    current_period_end: '2026-10-07T00:00:00Z',
    ...overrides,
  })

describe('getActivePlanSubscription', () => {
  it('finds the active plan among add-ons', () => {
    const addOn = subscription({ id: 'sub_addon', items: [item({ productType: 'addon' })] })
    const plan = subscription()
    chai.expect(getActivePlanSubscription([addOn, plan])).to.equal(plan)
  })

  it('counts a past due plan as active, like Stripe does', () => {
    const plan = subscription({ status: SubscriptionStatusEnum.past_due })
    chai.expect(getActivePlanSubscription([plan])).to.equal(plan)
  })

  it('skips a canceled plan', () => {
    chai.expect(getActivePlanSubscription([subscription({ status: SubscriptionStatusEnum.canceled })])).to.equal(null)
  })

  it('returns null without subscriptions', () => {
    chai.expect(getActivePlanSubscription([])).to.equal(null)
  })
})

describe('getPlanChange', () => {
  it('renews at the end of the current period', () => {
    chai.expect(getPlanChange(subscription())).to.deep.equal({ type: 'renewal', date: '2026-10-07T00:00:00Z' })
  })

  it('ends at the cancellation date', () => {
    const canceling = subscription({ cancel_at: '2026-10-07T00:00:00Z' })
    chai.expect(getPlanChange(canceling)).to.deep.equal({ type: 'cancellation', date: '2026-10-07T00:00:00Z' })
  })

  it('changes at the end of the current phase when the next phase has another price', () => {
    const changing = subscription({
      schedule: {
        status: SubscriptionScheduleStatusEnum.active,
        phases: [
          { start_date: 1786060800, end_date: 1791331200, items: [{ price: 'price_teams_monthly' }] },
          { start_date: 1791331200, end_date: 1822867200, items: [{ price: 'price_teams_yearly' }] },
        ],
      },
    })
    chai.expect(getPlanChange(changing)).to.deep.equal({
      type: 'scheduledChange',
      date: new Date(1791331200 * 1000).toISOString(),
      nextPriceId: 'price_teams_yearly',
    })
  })

  it('renews when the next phase keeps the same price', () => {
    const unchanged = subscription({
      schedule: {
        status: SubscriptionScheduleStatusEnum.active,
        phases: [
          { start_date: 1786060800, end_date: 1791331200, items: [{ price: 'price_teams_monthly' }] },
          { start_date: 1791331200, end_date: 1793923200, items: [{ price: 'price_teams_monthly' }] },
        ],
      },
    })
    chai.expect(getPlanChange(unchanged).type).to.equal('renewal')
  })

  it('ignores a schedule that is no longer active', () => {
    const released = subscription({
      schedule: {
        status: SubscriptionScheduleStatusEnum.released,
        phases: [
          { start_date: 1786060800, end_date: 1791331200, items: [{ price: 'price_teams_monthly' }] },
          { start_date: 1791331200, end_date: 1822867200, items: [{ price: 'price_teams_yearly' }] },
        ],
      },
    })
    chai.expect(getPlanChange(released).type).to.equal('renewal')
  })
})

describe('formatPlanPrice', () => {
  it('formats a monthly price', () => {
    chai.expect(formatPlanPrice(item().price)).to.equal('289.00 USD per month')
  })

  it('formats a yearly price', () => {
    const yearly = item({}, { recurring: { interval: 'year', interval_count: 1, usage_type: 'licensed' } })
    chai.expect(formatPlanPrice(yearly.price)).to.equal('289.00 USD per year')
  })

  it('leaves out an interval it cannot name', () => {
    const quarterly = item({}, { recurring: { interval: 'month', interval_count: 3, usage_type: 'licensed' } })
    chai.expect(formatPlanPrice(quarterly.price)).to.equal('289.00 USD')
  })

  it('returns null without a whole-cent amount', () => {
    chai.expect(formatPlanPrice(item({ unitAmount: null }).price)).to.equal(null)
  })
})
