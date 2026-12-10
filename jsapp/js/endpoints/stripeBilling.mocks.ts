import { SubscriptionStatusEnum } from '#/api/models/subscriptionStatusEnum'
import {
  getStripeCustomerPortalRetrieveMockHandler,
  getStripeSubscriptionsListMockHandler,
  getStripeSubscriptionsRetrieveResponseMock,
} from '#/api/react-query/other/msw'

/**
 * Mocks for a team on a monthly Teams plan: its Stripe customer from `/api/v2/stripe/customer-portal` and its plan
 * subscription from `/api/v2/stripe/subscriptions/`, with every field the UI shows fixed so stories render the same
 * each time.
 */

export const stripeCustomerPortalMock = () =>
  getStripeCustomerPortalRetrieveMockHandler({
    id: 'cus_teams',
    name: 'Peter Perez',
    email: 'peter.perez@kbtdev.org',
    phone: null,
    address: {
      line1: '120 Steel Street',
      line2: null,
      city: 'Barrie',
      state: 'ON',
      postal_code: 'L4M 2G2',
      country: 'CA',
    },
    balance: 0,
    currency: 'usd',
    billing_cycle_info: null,
    url: 'https://billing.stripe.com/p/session/test_mock',
  })

export const stripePlanSubscriptionsMock = () =>
  getStripeSubscriptionsListMockHandler({
    count: 1,
    next: null,
    previous: null,
    results: [
      getStripeSubscriptionsRetrieveResponseMock({
        id: 'sub_teams',
        status: SubscriptionStatusEnum.active,
        cancel_at: null,
        schedule: null,
        current_period_end: '2026-10-07T12:00:00Z',
        items: [
          {
            id: 'si_teams',
            price: {
              id: 'price_teams_monthly',
              currency: 'usd',
              type: 'recurring',
              recurring: { interval: 'month', interval_count: 1, usage_type: 'licensed' },
              unit_amount: 28900,
              human_readable_price: '$289.00 USD/month',
              active: true,
              product: { id: 'prod_teams', name: 'Teams', type: 'service', metadata: { product_type: 'plan' } },
            },
          },
        ],
      }),
    ],
  })
