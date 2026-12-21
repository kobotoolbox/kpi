import { ServerError } from './ServerError'
import type { OrvalFetchError } from './onErrorDefaultHandler'

/** A query `retry` that skips server answers, as those won't change on retry. */
export const retryNetworkErrors = (failureCount: number, error: OrvalFetchError) =>
  failureCount < 3 && !(error instanceof ServerError)
