import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { getApiErrorMessage } from '#/api/onErrorDefaultHandler'
import CenteredMessage from '#/components/common/centeredMessage.component'
import LoadingSpinner from '#/components/common/loadingSpinner'
import tableStore, { useTableSettingsQuery } from '#/components/submissions/tableStore'
import type { AssetResponse } from '#/dataInterface'
import { DataTable } from './table'
import { useDataTableBulkActions } from './useDataTableBulkActions'

interface DataTableWrapperProps {
  asset: AssetResponse
}

/**
 * Wrapper around DataTable (class component) used to inject hook-derived data.
 */
export default function DataTableWrapper(props: DataTableWrapperProps) {
  // Hook gathers all bulk-action derived state in one place.
  const { activeBulkActions, hasActiveBulkActionsCreatedByCurrentUser, currentUsername } = useDataTableBulkActions(
    props.asset.uid,
  )

  // `tableStore` is used by class components, so we hand it our client here.
  const queryClient = useQueryClient()
  useEffect(() => tableStore.setQueryClient(queryClient), [queryClient])
  const tableSettingsQuery = useTableSettingsQuery(props.asset.uid)

  // Wait for stored settings, so the table doesn't load with defaults first
  // and then fetch submissions again with the stored sorting.
  if (tableSettingsQuery.isPending) {
    return <LoadingSpinner />
  }

  // Not `isError`, as after a failed refetch there are still settings to show.
  if (tableSettingsQuery.isLoadingError) {
    return (
      <CenteredMessage message={getApiErrorMessage(tableSettingsQuery.error) || t('Error: could not load data.')} />
    )
  }

  return (
    <DataTable
      asset={props.asset}
      activeBulkActions={activeBulkActions}
      hasActiveBulkActionsCreatedByCurrentUser={hasActiveBulkActionsCreatedByCurrentUser}
      currentUsername={currentUsername}
      tableSettings={tableSettingsQuery.data}
    />
  )
}
