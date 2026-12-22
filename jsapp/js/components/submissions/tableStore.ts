import { MutationObserver, type QueryClient, useQueryClient } from '@tanstack/react-query'
import { countPendingAssetSettingsSaves } from '#/api/countPendingAssetSettingsSaves'
import type { BulkActionResponse } from '#/api/models/bulkActionResponse'
import type { OrvalFetchError } from '#/api/onErrorDefaultHandler'
import { queryClient as appQueryClient } from '#/api/queryClient'
import {
  getMeAssetSettingsRetrieveQueryKey,
  getMeAssetSettingsUpdateMutationOptions,
  type meAssetSettingsRetrieveResponse,
  useMeAssetSettingsRetrieve,
} from '#/api/react-query/user-team-organization-usage'
import { retryNetworkErrors } from '#/api/retryNetworkErrors'
import { DATA_TABLE_SETTINGS, VALIDATION_STATUS_ID_PROP } from '#/components/submissions/tableConstants'
import type { SortValues } from '#/components/submissions/tableConstants'
import { getFrozenColumns, getHiddenColumns, getSortBy } from '#/components/submissions/tableSettingsUtils'
import { getAllDataColumns } from '#/components/submissions/tableUtils'
import type { AssetResponse, AssetTableSettings, SubmissionResponse } from '#/dataInterface'
import { getRouteAssetUid } from '#/router/routerUtils'
import { recordEntries } from '#/utils'

/** Data Table's `display_type` in `/me/asset-settings/`. */
export const DATA_TABLE_DISPLAY_TYPE = 'data-table'

function selectTableSettings(response: meAssetSettingsRetrieveResponse | undefined): Readonly<AssetTableSettings> {
  return response?.status === 200 || response?.status === 201 ? (response.data.settings as AssetTableSettings) : {}
}

/**
 * Saves Data Table settings (sorting, hidden and frozen columns, etc.) per user and per asset, through
 * `/me/asset-settings/`.
 *
 * NOTE: we assume this is used only on the table route, i.e. assetUid comes
 * from url.
 *
 * NOTE: React components should read settings with `useTableSettingsQuery`.
 */
class TableStore {
  private queryClient: QueryClient = appQueryClient

  /** Class components can't reach the provider's client, so `DataTableWrapper` passes it here. */
  setQueryClient(queryClient: QueryClient) {
    this.queryClient = queryClient
  }

  /** Settings of the asset from the current route. Don't mutate them. */
  getTableSettings(): Readonly<AssetTableSettings> {
    const assetUid = getRouteAssetUid()
    return selectTableSettings(
      assetUid
        ? this.queryClient.getQueryData(getMeAssetSettingsRetrieveQueryKey(assetUid, DATA_TABLE_DISPLAY_TYPE))
        : undefined,
    )
  }

  /**
   * @param newTableSettings - will be merged into current settings. Passing
   * `null` or an empty list for a setting brings back its default.
   */
  saveTableSettings(newTableSettings: AssetTableSettings) {
    const assetUid = getRouteAssetUid()
    if (assetUid === null) {
      console.error('No asset?')
      return
    }

    const mergedSettings = { ...this.getTableSettings(), ...newTableSettings }
    // `null` and `[]` mean "use default", so there's no point storing them.
    const settings = Object.fromEntries(
      recordEntries(mergedSettings).filter(([, value]) => value !== null && !(Array.isArray(value) && !value.length)),
    )

    const mutation = new MutationObserver(this.queryClient, getMeAssetSettingsUpdateMutationOptions())
    mutation
      .mutate({ uidAsset: assetUid, displayType: DATA_TABLE_DISPLAY_TYPE, data: { settings } })
      // `onErrorDefaultHandler` already told the user.
      .catch(() => {})
      // Nothing unsubscribes from it, so this lets the cache drop the mutation.
      .finally(() => mutation.reset())
  }

  /** Returns a list of columns that user can hide */
  getHideableColumns(asset: AssetResponse, submissions: SubmissionResponse[], bulkActions?: BulkActionResponse[]) {
    const columns = getAllDataColumns(asset, submissions, bulkActions)
    // Validation status is not submission data, so `getAllDataColumns` doesn't
    // return it, but users still get to hide this column. It goes first, to
    // match its position in Data Table.
    columns.unshift(VALIDATION_STATUS_ID_PROP)
    return columns
  }

  /** A copy, so callers can edit it. */
  getHiddenColumns(): string[] {
    return [...getHiddenColumns(this.getTableSettings())]
  }

  /** Freezes or unfreezes given column, leaving other frozen columns as they are. */
  setFrozenColumn(fieldId: string, isFrozen: boolean) {
    const otherColumns = getFrozenColumns(this.getTableSettings()).filter((id) => id !== fieldId)
    const newFrozenColumns = isFrozen ? [...otherColumns, fieldId] : otherColumns
    this.saveTableSettings({ [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: newFrozenColumns })
  }

  setSortBy(fieldId: string, sortValue: SortValues | null) {
    const newSortBy = sortValue === null ? null : { fieldId, value: sortValue }
    this.saveTableSettings({ [DATA_TABLE_SETTINGS.SORT_BY]: newSortBy })
  }

  showAllFields() {
    this.setHiddenColumns([])
  }

  hideField(fieldId: string) {
    this.setHiddenColumns([...this.getHiddenColumns(), fieldId])
  }

  setHiddenColumns(hiddenColumns: string[]) {
    const tableSettings = this.getTableSettings()
    const settingsObj: AssetTableSettings = {
      [DATA_TABLE_SETTINGS.HIDDEN_COLUMNS]: hiddenColumns,
      // Hidden columns can't stay frozen, so we unfreeze them.
      [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: getFrozenColumns(tableSettings).filter((id) => !hiddenColumns.includes(id)),
    }

    // Data can't stay sorted by a hidden column.
    const sortBy = getSortBy(tableSettings)
    if (sortBy && hiddenColumns.includes(sortBy.fieldId)) {
      settingsObj[DATA_TABLE_SETTINGS.SORT_BY] = null
    }

    this.saveTableSettings(settingsObj)
  }
}

const tableStore = new TableStore()

export default tableStore

/** Settings of given asset, re-rendering on every change. */
export function useTableSettingsQuery(assetUid: string) {
  const queryClient = useQueryClient()
  return useMeAssetSettingsRetrieve<Readonly<AssetTableSettings>, OrvalFetchError>(assetUid, DATA_TABLE_DISPLAY_TYPE, {
    query: {
      queryKey: getMeAssetSettingsRetrieveQueryKey(assetUid, DATA_TABLE_DISPLAY_TYPE),
      select: selectTableSettings,
      // A refetch during a save can bring back old settings for the next save to send. The last save refetches anyway.
      staleTime: () =>
        countPendingAssetSettingsSaves(queryClient, assetUid, DATA_TABLE_DISPLAY_TYPE) ? Number.POSITIVE_INFINITY : 0,
      // So a server error shows right away, not after all the retries.
      retry: retryNetworkErrors,
      // `DataTableWrapper` shows the error instead of the table.
      throwOnError: () => false,
    },
  })
}
