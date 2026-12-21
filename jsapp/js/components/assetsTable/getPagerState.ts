export interface PagerState {
  /** "3/12" with an exact page count, "3" without one */
  label: string
  isFirstPage: boolean
  isLastPage: boolean
}

/**
 * What the Previous/Next pager shows, or `null` until either `totalPages` or `hasNextPage` is known
 *
 * @param currentPage - Zero-based
 * @param totalPages - Omit when the total isn't known exactly
 */
export function getPagerState(currentPage: number, totalPages?: number, hasNextPage?: boolean): PagerState | null {
  const naturalCurrentPage = currentPage + 1
  if (typeof totalPages === 'number') {
    return {
      label: `${naturalCurrentPage}/${totalPages || 1}`,
      isFirstPage: currentPage === 0,
      isLastPage: naturalCurrentPage >= totalPages,
    }
  }
  if (typeof hasNextPage === 'boolean') {
    return {
      label: String(naturalCurrentPage),
      isFirstPage: currentPage === 0,
      isLastPage: !hasNextPage,
    }
  }
  return null
}
