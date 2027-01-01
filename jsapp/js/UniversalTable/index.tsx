import React, { useEffect } from 'react'

import type { UseQueryResult } from '@tanstack/react-query'
import { type LimitedCount, getKnownPageCount, isExactCount } from '#/api/limitedCount'
import type { ErrorDetail } from '#/api/models/errorDetail'
import UniversalTableCore from './UniversalTableCore'
import type { UniversalTableColumn } from './UniversalTableCore'

export type { UniversalTableColumn } from './UniversalTableCore'

export interface Pagination {
  limit: number
  start: number
}

export interface PaginatedListResponseData<Datum = never> {
  count: LimitedCount
  /** @nullable */
  next?: string | null
  /** @nullable */
  previous?: string | null
  results: Datum[]
}

export type PaginatedListResponse<Datum = never> =
  | PaginatedListResponse.Ok<Datum>
  | PaginatedListResponse.Unauthorized
  | PaginatedListResponse.Forbidden
  | PaginatedListResponse.NotFound

export namespace PaginatedListResponse {
  export interface Ok<Datum = never> {
    data: PaginatedListResponseData<Datum>
    status: 200
  }
  export interface Unauthorized {
    data: unknown
    status: 401
  }
  export interface Forbidden {
    data: unknown
    status: 403
  }
  export interface NotFound {
    data: unknown
    status: 404
  }
}

interface UniversalTableProps<Datum, TError = Error | ErrorDetail> {
  // Below are props from `UniversalTable` that should come from the parent
  // component (these are kind of "configuration" props). The other
  // `UniversalTable` props are being handled here internally.
  columns: Array<UniversalTableColumn<Datum>>
  /** See `UniversalTableCore`. */
  getRowId?: (row: Datum, index: number) => string
  queryResult: UseQueryResult<PaginatedListResponse<Datum>, TError>
  pagination: Pagination
  setPagination: (pagination: Pagination) => unknown
  /**
   * Maximum height of the table. Setting this makes the table internally scrollable with a sticky header.
   *
   * Internally results in CSS property `max-height` being set on the container element, so you can pass any valid value.
   */
  maxHeight?: number | string
  /** To display contextual empty message when zero rows. See `UniversalTableCore` for the fallback and timing. */
  emptyMessage?: React.ReactNode
  /** Used to inject infinite scroll observers or footer info into the table. */
  bottomContent?: React.ReactNode
  /**
   * Controls when spinner overlay is shown.
   * - `fetching` shows spinner for all fetches, including background refetches.
   * - `loading` shows spinner only while there is no data yet.
   */
  spinnerVisibility?: 'fetching' | 'loading'
}

export const PAGE_SIZES = [10, 30, 50, 100]
export const DEFAULT_PAGE_SIZE = PAGE_SIZES[0]

/**
 * Displays paginated data directly from a `react-query` hook.
 * For displaying custom data structures use UniversalTableCore directly.
 *
 * Boilerplate:
 *
 * ```tsx
 * import UniversalTable, { DEFAULT_PAGE_SIZE } from '#/UniversalTable'
 *
 * const Example = () => {
 *   const [pagination, setPagination] = useState({
 *     limit: DEFAULT_PAGE_SIZE,
 *     start: 0,
 *   })
 *   const queryResult = useQuery({
 *     ...
 *   })
 *   return <UniversalTable<Datum>
 *     pagination={pagination}
 *     setPagination={setPagination}
 *     queryResult={queryResult}
 *     columns={[
 *       { key: 'name', label: t('Name'), cellFormatter: (datum: Datum) => datum.name.toLowerCase() },
 *       ...
 *     ]}
 *   />
 * }
 * ```
 */
export default function UniversalTable<Datum, TError = Error>({
  columns,
  getRowId,
  pagination,
  queryResult,
  setPagination,
  maxHeight,
  emptyMessage,
  bottomContent,
  spinnerVisibility = 'fetching',
}: UniversalTableProps<Datum, TError>) {
  const responseData = queryResult.data?.status === 200 ? queryResult.data.data : undefined
  const currentPageIndex = Math.ceil(pagination.start / pagination.limit)
  const pageCount = getKnownPageCount(
    responseData?.count,
    pagination.limit,
    currentPageIndex,
    Boolean(responseData?.next),
  )

  const isOnEmptyLaterPage =
    responseData !== undefined &&
    responseData.results.length === 0 &&
    pagination.start > 0 &&
    !queryResult.isFetching &&
    !queryResult.isPlaceholderData

  // The list shrank under the current page (rows deleted or filtered elsewhere), so step back until there is data
  useEffect(() => {
    if (isOnEmptyLaterPage) {
      setPagination({ ...pagination, start: Math.max(0, pagination.start - pagination.limit) })
    }
  }, [isOnEmptyLaterPage])

  const isSpinnerVisible = spinnerVisibility === 'loading' ? queryResult.isLoading : queryResult.isFetching

  if (queryResult.data?.status !== 200) return null

  return (
    <UniversalTableCore<Datum>
      columns={columns}
      getRowId={getRowId}
      data={queryResult.data?.data.results ?? []}
      isSpinnerVisible={isSpinnerVisible}
      maxHeight={maxHeight}
      emptyMessage={emptyMessage}
      bottomContent={bottomContent}
      pageIndex={currentPageIndex}
      pageCount={pageCount}
      isPageCountExact={isExactCount(responseData?.count)}
      pageSize={pagination.limit}
      pageSizeOptions={PAGE_SIZES}
      onRequestPaginationChange={(newPageInfo, oldPageInfo) => {
        // Calculate new start and limit from what we've got
        let newStart = newPageInfo.pageIndex * newPageInfo.pageSize
        const newLimit = newPageInfo.pageSize

        // If we change page size, we switch back to first page
        if (newPageInfo.pageSize !== oldPageInfo.pageSize) {
          newStart = 0
        }

        setPagination({ limit: newLimit, start: newStart })
      }}
    />
  )
}
