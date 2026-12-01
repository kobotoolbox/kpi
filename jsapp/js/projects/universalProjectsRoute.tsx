import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import cx from 'classnames'
import { toJS } from 'mobx'
import { observer } from 'mobx-react-lite'
import React, { useState, useEffect } from 'react'
import Dropzone from 'react-dropzone'
import OrgInviteAcceptedBanner from '#/account/organization/invites/OrgInviteAcceptedBanner'
import OrgInviteModalWrapper from '#/account/organization/invites/OrgInviteModalWrapper'
import { fetchPostUrl, handleApiFail } from '#/api'
import { INFINITE_QUERY_KEY_MARKER } from '#/api/mutation-defaults/common'
import { fetchWithAuth } from '#/api/orval.mutator'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import Button from '#/components/common/button'
import Icon from '#/components/common/icon'
import ProjectOwnershipTransferModalWithBanner from '#/components/permissions/transferProjects/projectOwnershipTransferModalWithBanner'
import LimitNotifications from '#/components/usageLimits/limitNotifications.component'
import type { AssetResponse, PaginatedResponse, ProjectViewAsset } from '#/dataInterface'
import { dropImportXLSForms } from '#/dropzone.utils'
import ProjectsTable from '#/projects/projectsTable/projectsTable'
import { useProfile } from '#/stores/useProfile'
import { notify, validFileTypes } from '#/utils'
import customViewStore, { PAGE_SIZE } from './customViewStore'
import ProjectsFilter from './projectViews/ProjectsFilter'
import projectViewsStore from './projectViews/projectViewsStore'
import ProjectsFieldsSelector from './projectViews/projectsFieldsSelector'
import ViewSwitcher from './projectViews/viewSwitcher'
import ProjectBulkActions from './projectsTable/projectBulkActions'
import ProjectQuickActions from './projectsTable/projectQuickActions'
import ProjectQuickActionsEmpty from './projectsTable/projectQuickActionsEmpty'

// Constants and types
import type { ProjectFieldName, ProjectsFilterDefinition } from './projectViews/constants'

// Styles
import styles from './projectViews.module.scss'

interface UniversalProjectsRouteProps {
  // Props to satisfy `customViewStore.setUp` function
  viewUid: string
  baseUrl: string
  defaultVisibleFields: ProjectFieldName[]
  includeTypeFilter: boolean
  // Props for filtering and ordering
  defaultOrderableFields: ProjectFieldName[]
  defaultExcludedFields: ProjectFieldName[]
  /** Pass this to display export button */
  isExportButtonVisible: boolean
}

/**
 * Component responsible for rendering every possible projects route. It relies
 * heavily on `customViewStore` and has the least possible amount of custom code,
 * assuming every route wants the same functionalities.
 */
function UniversalProjectsRoute(props: UniversalProjectsRouteProps) {
  const [projectViews] = useState(projectViewsStore)
  const [customView] = useState(customViewStore)
  const [selectedRows, setSelectedRows] = useState<string[]>([])
  const profile = useProfile()
  const [organization] = useOrganizationAssumed()
  const routeKey = `${props.viewUid}:${props.baseUrl}`
  const [configuredRouteKey, setConfiguredRouteKey] = useState<string>()

  // Keep the loaded pages together so the list can restart after an import
  const queryClient = useQueryClient()
  const params = customView.constructFullQueryParams(new URL(props.baseUrl))
  const queryString = params.toString()
  // We need to update the search params for the initial page
  const firstPageUrl = new URL(props.baseUrl)
  firstPageUrl.search = queryString
  const queryKey = ['project-assets', props.viewUid, props.baseUrl, queryString, INFINITE_QUERY_KEY_MARKER] as const

  const assetsQuery = useInfiniteQuery({
    queryKey,
    enabled: configuredRouteKey === routeKey,
    // Start with the first page
    initialPageParam: firstPageUrl.toString(),
    queryFn: async ({ pageParam, signal }) => {
      const response = await fetchWithAuth<{
        data: PaginatedResponse<AssetResponse | ProjectViewAsset>
      }>(pageParam, { method: 'GET', signal })
      return response.data
    },
    getNextPageParam: (lastPage) => lastPage.next ?? undefined,
  })

  const assets = assetsQuery.data?.pages.flatMap((page) => page.results) ?? []

  const onImportComplete = () => {
    // Restart the list so imported projects appear at the top
    // Reset all `project-assets` queries: an import may finish after navigation,
    // leaving the newly active list with stale pages and pagination offsets.
    void queryClient.resetQueries({ queryKey: ['project-assets'] })
  }

  useEffect(() => {
    customView.setUp(props.viewUid, props.baseUrl, props.defaultVisibleFields, props.includeTypeFilter)
    setConfiguredRouteKey(routeKey)
  }, [customView, props.viewUid, props.baseUrl, props.defaultVisibleFields, props.includeTypeFilter, routeKey])

  // Clear selected rows when the current list changes
  useEffect(() => {
    setSelectedRows([])
  }, [props.viewUid, props.baseUrl, queryString])

  // Reset selected rows when the list resets but not when loading additional pages
  useEffect(() => {
    if (assetsQuery.data === undefined) setSelectedRows([])
  }, [assetsQuery.data])

  /** Returns a list of names for fields that have at least 1 filter defined. */
  const getFilteredFieldsNames = () => {
    const outcome: ProjectFieldName[] = []
    customView.filters.forEach((item: ProjectsFilterDefinition) => {
      if (item.fieldName !== undefined) {
        outcome.push(item.fieldName)
      }
    })
    return outcome
  }

  /**
   * Note: for now the export function only supports custom proejct views.
   */
  const exportAllData = () => {
    const foundView = projectViews.getView(props.viewUid)
    if (foundView) {
      fetchPostUrl(foundView.assets_export, { uid: props.viewUid }).then(() => {
        notify.warning(t("Export is being generated, you will receive an email when it's done"))
      }, handleApiFail)
    } else {
      notify.error(t("We couldn't create the export, please try again later or contact support"))
    }
  }

  const selectedAssets = assets.filter((asset) => selectedRows.includes(asset.uid))

  const onDrop = (
    acceptedFiles: Parameters<typeof dropImportXLSForms>[0],
    rejectedFiles: Parameters<typeof dropImportXLSForms>[1],
  ) => {
    dropImportXLSForms(acceptedFiles, rejectedFiles, {
      feedbackMode: 'toast',
      onImportComplete,
    })
  }

  /** Filters out excluded fields */
  const getTableVisibleFields = () => {
    const outcome = toJS(customView.fields) || customView.defaultVisibleFields
    return outcome.filter((fieldName) => !props.defaultExcludedFields.includes(fieldName))
  }

  return (
    <Dropzone onDrop={onDrop} noClick multiple accept={validFileTypes()}>
      {({ getRootProps, getInputProps, isDragActive }) => (
        <div
          {...getRootProps({
            className: cx(styles.dropzone, { [styles.dropzoneActive]: isDragActive }),
          })}
        >
          <input {...getInputProps()} />

          <div className={styles.dropzoneOverlay}>
            <Icon name='upload' size='xl' />
            <h1>{t('Drop files to upload')}</h1>
          </div>

          <section className={styles.root}>
            <ProjectOwnershipTransferModalWithBanner />

            <OrgInviteModalWrapper />

            {profile.currentLoggedAccount && (
              <OrgInviteAcceptedBanner username={profile.currentLoggedAccount.username} organization={organization} />
            )}

            <LimitNotifications pageCanShowModal />

            <header className={styles.header}>
              <ViewSwitcher selectedViewUid={props.viewUid} />

              <ProjectsFilter
                onFiltersChange={customView.setFilters.bind(customView)}
                filters={toJS(customView.filters)}
                excludedFields={props.defaultExcludedFields}
              />

              <ProjectsFieldsSelector
                onFieldsChange={customView.setFields.bind(customView)}
                defaultVisibleFields={props.defaultVisibleFields}
                selectedFields={toJS(customView.fields)}
                excludedFields={props.defaultExcludedFields}
              />

              {props.isExportButtonVisible && (
                <Button
                  type='secondary'
                  size='s'
                  startIcon='download'
                  label={t('Export all data')}
                  onClick={exportAllData}
                />
              )}

              {selectedAssets.length === 0 && (
                <div className={styles.actions}>
                  <ProjectQuickActionsEmpty />
                </div>
              )}

              {selectedAssets.length === 1 && (
                <div className={styles.actions}>
                  <ProjectQuickActions asset={selectedAssets[0]} />
                </div>
              )}

              {selectedAssets.length > 1 && (
                <div className={styles.actions}>
                  <ProjectBulkActions assets={selectedAssets} />
                </div>
              )}
            </header>

            <ProjectsTable
              assets={assets}
              isLoading={assetsQuery.isPending || profile.isPending}
              highlightedFields={getFilteredFieldsNames()}
              visibleFields={getTableVisibleFields()}
              orderableFields={props.defaultOrderableFields}
              order={customView.order}
              onChangeOrderRequested={customView.setOrder.bind(customView)}
              onHideFieldRequested={customView.hideField.bind(customView)}
              onRequestLoadNextPage={() => {
                void assetsQuery.fetchNextPage()
              }}
              hasMorePages={assetsQuery.hasNextPage ?? false}
              isLoadingNextPage={assetsQuery.isFetchingNextPage}
              hasNextPageError={assetsQuery.isFetchNextPageError}
              showEndMessage={assets.length > PAGE_SIZE}
              selectedRows={selectedRows}
              onRowsSelected={setSelectedRows}
            />
          </section>
        </div>
      )}
    </Dropzone>
  )
}

export default observer(UniversalProjectsRoute)
