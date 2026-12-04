import envStore from '#/envStore'

/** A list's `count`: 'many' past `limited_count_max_rows` (see `/environment`), 'unknown' when counting timed out */
export type LimitedCount = number | 'many' | 'unknown'

/** Whether the API counted every item */
export function isExactCount(count: LimitedCount | undefined): count is number {
  return typeof count === 'number'
}

/**
 * The count as users read it: "17", "4999+" or "unknown"
 *
 * @param limit - Where the API stops counting
 */
export function formatCount(count: LimitedCount, limit = envStore.data.limited_count_max_rows): string {
  if (count === 'many') {
    return `${limit}+`
  }
  if (count === 'unknown') {
    return t('unknown')
  }
  return String(count)
}

/** Pages needed for `count` items, or `undefined` when the count isn't exact */
export function getPageCount(count: LimitedCount | undefined, pageSize: number): number | undefined {
  return isExactCount(count) ? Math.ceil(count / pageSize) : undefined
}
