import { http, HttpResponse, delay } from 'msw'
import type { OrganizationOwnershipTransfer } from '#/api/models/organizationOwnershipTransfer'
import { OrganizationOwnershipTransferStatusEnum } from '#/api/models/organizationOwnershipTransferStatusEnum'
import {
  getOrganizationsOwnershipTransfersAcceptPartialUpdateMockHandler,
  getOrganizationsOwnershipTransfersRetrieveMockHandler,
  getOrganizationsOwnershipTransfersRetrieveResponseMock,
} from '#/api/react-query/user-team-organization-usage/msw'

/**
 * Mocks for `/api/v2/organizations/{uid}/ownership-transfers/{uid}/` and its `accept/` and `decline/` actions.
 *
 * Only the 200s have generated handlers - the rest of what these endpoints answer with is a non-2xx.
 */

const TRANSFER_URL = '*/api/v2/organizations/:uidOrganization/ownership-transfers/:uid{/}?'
const ACCEPT_URL = '*/api/v2/organizations/:uidOrganization/ownership-transfers/:uid/accept{/}?'
const DECLINE_URL = '*/api/v2/organizations/:uidOrganization/ownership-transfers/:uid/decline{/}?'

export const OWNERSHIP_TRANSFER_ORG_ID = 'orgTPJXhV6Mvvx8CqUyTNk9s'
export const OWNERSHIP_TRANSFER_UID = 'poiKfDp8TmzRaR5kyAy4CwQ7'

/** A pending transfer, with every field fixed so the stories render the same each time. */
export const ownershipTransferMock = (
  overrides: Partial<OrganizationOwnershipTransfer> = {},
): OrganizationOwnershipTransfer =>
  getOrganizationsOwnershipTransfersRetrieveResponseMock({
    uid: OWNERSHIP_TRANSFER_UID,
    organization_id: OWNERSHIP_TRANSFER_ORG_ID,
    organization_name: 'Field Research Collective',
    sender: 'ada',
    sender_name: 'Ada Lovelace',
    sender_email: 'ada@kbtdev.org',
    recipient: 'grace',
    status: OrganizationOwnershipTransferStatusEnum.pending,
    billing_review_requested: false,
    created: '2026-11-20T10:00:00Z',
    modified: '2026-11-20T10:00:00Z',
    ...overrides,
  })

export const ownershipTransferRetrieveMock = (overrides: Partial<OrganizationOwnershipTransfer> = {}) =>
  getOrganizationsOwnershipTransfersRetrieveMockHandler(ownershipTransferMock(overrides))

/**
 * What a user gets for a transfer they aren't the sender or recipient of, or that doesn't exist. The message is
 * DRF's own.
 */
export const ownershipTransferRetrieveNotFoundMock = () =>
  http.get(TRANSFER_URL, () => HttpResponse.json({ detail: 'Not found.' }, { status: 404 }))

/** A server failure, with an error page rather than JSON. */
export const ownershipTransferRetrieveServerErrorMock = () =>
  http.get(TRANSFER_URL, () => new HttpResponse('Server Error (500)', { status: 500 }))

export const ownershipTransferAcceptMock = () =>
  getOrganizationsOwnershipTransfersAcceptPartialUpdateMockHandler(
    ownershipTransferMock({ status: OrganizationOwnershipTransferStatusEnum.accepted }),
  )

/**
 * The transfer was cancelled or expired after it loaded. The message is the backend's `TRANSFER_NOT_PENDING_ERROR`.
 */
export const ownershipTransferAcceptNotPendingMock = () =>
  http.patch(ACCEPT_URL, () => HttpResponse.json({ detail: 'Transfer is not pending.' }, { status: 400 }))

/** Someone other than the recipient, e.g. the sender, tried to accept. The message is DRF's own. */
export const ownershipTransferAcceptForbiddenMock = () =>
  http.patch(ACCEPT_URL, () =>
    HttpResponse.json({ detail: 'You do not have permission to perform this action.' }, { status: 403 }),
  )

/** A server failure, with an error page rather than JSON. */
export const ownershipTransferAcceptServerErrorMock = () =>
  http.patch(ACCEPT_URL, () => new HttpResponse('Server Error (500)', { status: 500 }))

/** Everything a scenario can vary, for previewing the modal's states by hand. */
export interface OwnershipTransferScenario {
  /** How loading the transfer goes */
  load: 'succeeds' | 'not found (404)' | 'server error (500)' | 'never responds'
  /** Status of the loaded transfer */
  status: OrganizationOwnershipTransferStatusEnum
  /** How accepting or declining goes */
  response: 'succeeds' | 'not pending (400)' | 'not the recipient (403)' | 'server error (500)'
}

/**
 * Handlers for loading, accepting and declining a transfer, which answer according to whatever `getScenario` returns
 * at the time of the request.
 */
export const ownershipTransferScenarioMocks = (getScenario: () => OwnershipTransferScenario) => {
  const respond = (successStatus: OrganizationOwnershipTransferStatusEnum) => () => {
    switch (getScenario().response) {
      case 'succeeds':
        return HttpResponse.json(ownershipTransferMock({ status: successStatus }))
      case 'not pending (400)':
        return HttpResponse.json({ detail: 'Transfer is not pending.' }, { status: 400 })
      case 'not the recipient (403)':
        return HttpResponse.json({ detail: 'You do not have permission to perform this action.' }, { status: 403 })
      case 'server error (500)':
        return new HttpResponse('Server Error (500)', { status: 500 })
    }
  }

  return [
    http.get(TRANSFER_URL, async () => {
      const { load, status } = getScenario()
      switch (load) {
        case 'succeeds':
          return HttpResponse.json(ownershipTransferMock({ status }))
        case 'not found (404)':
          return HttpResponse.json({ detail: 'Not found.' }, { status: 404 })
        case 'server error (500)':
          return new HttpResponse('Server Error (500)', { status: 500 })
        case 'never responds':
          await delay('infinite')
          return undefined
      }
    }),
    http.patch(ACCEPT_URL, respond(OrganizationOwnershipTransferStatusEnum.accepted)),
    http.patch(DECLINE_URL, respond(OrganizationOwnershipTransferStatusEnum.declined)),
  ]
}
