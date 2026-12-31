import './table.scss'
import { Stack } from '@mantine/core'
import cx from 'classnames'
import { isEqual, throttle } from 'lodash-es'
import React from 'react'
import Markdown from 'react-markdown'
import ReactTable from 'react-table'
import type { CellInfo } from 'react-table'
import { actions } from '#/actions'
import { handleApiFail } from '#/api'
import { flattenErrorBody } from '#/api/flattenErrorBody'
import { type LimitedCount, formatCount, getKnownPageCount, getPageCount, isExactCount } from '#/api/limitedCount'
import type { BulkActionResponse } from '#/api/models/bulkActionResponse'
import { renderQuestionTypeIcon } from '#/assetUtils'
import bem from '#/bem'
import CheckboxNew from '#/components/common/CheckboxNew'
import Alert from '#/components/common/alert'
import Button from '#/components/common/button'
import CenteredMessage from '#/components/common/centeredMessage.component'
import LoadingSpinner from '#/components/common/loadingSpinner'
import { PERMISSIONS_CODENAMES } from '#/components/permissions/permConstants'
import { userCan, userCanPartially, userHasPermForSubmission } from '#/components/permissions/utils'
import { getSupplementalPathParts } from '#/components/processing/processingUtils'
import { AudioDurationsProvider } from '#/components/submissions/AudioDurationsContext'
import BulkProcessingBanner from '#/components/submissions/BulkProcessingBanner'
import DataTableCell from '#/components/submissions/DataTableCell'
import TableDropdownFilter from '#/components/submissions/TableDropdownFilter'
import TablePagination from '#/components/submissions/TablePagination'
import TableTextFilter from '#/components/submissions/TableTextFilter'
import {
  getVisibleBulkProcessingSubmissionUuidsToRefresh,
  hasAnyTranscribableAudio,
  hasAnyTranslatableTranscript,
  isBulkProcessingCellInProgress,
} from '#/components/submissions/bulkProcessingUtils'
import ColumnsHideDropdown from '#/components/submissions/columnsHideDropdown'
import { goToSubmission } from '#/components/submissions/single/submissionRouting'
import type { SubmissionListPosition } from '#/components/submissions/single/submissionRouting'
import { hasAnyUnacceptedAutomaticContent } from '#/components/submissions/submissionUtils'
import type {
  DataTableSelectedRows,
  ReactTableInstance,
  ReactTableState,
  TableColumn,
} from '#/components/submissions/table.types'
import TableBulkCheckbox from '#/components/submissions/tableBulkCheckbox'
import TableBulkOptions from '#/components/submissions/tableBulkOptions'
import TableColumnSortDropdown from '#/components/submissions/tableColumnSortDropdown'
import {
  CELLS_WIDTH_OVERRIDES,
  DATA_TABLE_SETTINGS,
  DEFAULT_DATA_CELL_WIDTH,
  MAX_FROZEN_WIDTH_RATIO,
  SUBMISSION_ACTIONS_ID,
  type SortValues,
  VALIDATION_STATUS_ID_PROP,
} from '#/components/submissions/tableConstants'
import {
  getFieldSortValue,
  getFrozenColumns,
  getShowGroupName,
  getShowHXLTags,
  getSortBy,
  getTranslationIndex,
  isFieldFrozen,
  isFieldVisible,
} from '#/components/submissions/tableSettingsUtils'
import tableStore from '#/components/submissions/tableStore'
import {
  buildColumnRowFinder,
  buildFilterQuery,
  getAllDataColumnsWithAliases,
  getColumnHXLTags,
  getColumnLabel,
  getTableSort,
  getVisibleAudioXpaths,
  isTableColumnFilterableByDropdown,
  isTableColumnFilterableByTextInput,
  selectNestedRow,
} from '#/components/submissions/tableUtils'
import type {
  ValidationStatusOption,
  ValidationStatusOptionName,
} from '#/components/submissions/validationStatus.constants'
import {
  VALIDATION_STATUS_NO_OPTION,
  VALIDATION_STATUS_OPTIONS,
  VALIDATION_STATUS_SHOW_ALL_OPTION,
  ValidationStatusAdditionalName,
} from '#/components/submissions/validationStatus.constants'
import ValidationStatusDropdown from '#/components/submissions/validationStatusDropdown'
import { EnketoActions, GROUP_TYPES_BEGIN, QUESTION_TYPES } from '#/constants'
import type { AnyRowTypeName } from '#/constants'
import type {
  AssetResponse,
  AssetTableSettings,
  FailResponse,
  GetSubmissionsOptions,
  PaginatedSubmissionsResponse,
  SubmissionResponse,
  SurveyChoice,
  SurveyRow,
  ValidationStatusResponse,
} from '#/dataInterface'
import { dataInterface } from '#/dataInterface'
import enketoHandler from '#/enketoHandler'
import { getSupportUrl } from '#/supportUrls'
import { addDefaultUuidPrefix, getSubmissionRootUuid, notify, recordKeys } from '#/utils'
import ActionIcon from '../common/ActionIcon'
import LimitNotifications from '../usageLimits/limitNotifications.component'
import { openBulkApproveModal } from './BulkProcessingModals/BulkApproveModal'
import { openBulkTranscriptionModal } from './BulkProcessingModals/BulkTranscriptionModal'
import { openBulkTranslationModal } from './BulkProcessingModals/BulkTranslationModal'
import { openTableSettingsModal } from './openTableSettingsModal'

const DEFAULT_PAGE_SIZE = 30
const ROW_REFRESH_ERROR_NOTIFY_COOLDOWN_MS = 60 * 1000

/** A page of rows, and the list it was taken from. */
interface DisplayedList extends Omit<SubmissionListPosition, 'index'> {
  /** Where the page starts in the list. */
  start: number
}

interface DataTableProps {
  asset: AssetResponse
  activeBulkActions?: BulkActionResponse[]
  hasActiveBulkActionsCreatedByCurrentUser?: boolean
  currentUsername?: string
  /** From `useTableSettingsQuery`, so changes re-render the table. */
  tableSettings: Readonly<AssetTableSettings>
}

interface DataTableState {
  loading: boolean
  submissions: SubmissionResponse[]
  columns: any[]
  isFullscreen: boolean
  pageSize: number
  currentPage: number
  error: string | boolean
  errorNumber: number | null
  errorStatus: string | null
  showLabels: boolean
  translationIndex: number
  showGroupName: boolean
  showHXLTags: boolean
  resultsTotal: LimitedCount
  /** Whether the list goes on past the page on display. */
  hasNextPage: boolean
  /** A list of rows that are selected. */
  selectedRows: DataTableSelectedRows
  selectAll: boolean
  /** state of react-table table */
  fetchState?: ReactTableState
  /** instance data of react-table table */
  fetchInstance?: ReactTableInstance
  lastChecked: string | null
  shiftSelection: DataTableSelectedRows
  /** Too wide frozen columns don't stay in place, see `positionFrozenColumns`. */
  areFrozenColumnsTooWide: boolean
}

/**
 * @prop {object} asset
 */
export class DataTable extends React.Component<DataTableProps, DataTableState> {
  /**
   * Store this value only to be able to check whether user is scrolling
   * horizontally or vertically.
   */
  tableScrollTop = 0
  /**
   * Store this value of the 'left' value of frozen columns, maintaining
   * their alignment during horizontal scrolling or pagination.
   */
  frozenLeftRef = 0

  private lastRowRefreshErrorNotifiedAt = 0

  private unlisteners: Function[] = []

  /** What each request asked for, so its rows can be matched to it when they arrive. */
  private readonly requestedLists = new WeakMap<GetSubmissionsOptions, DisplayedList>()

  /**
   * Where the rows on display came from, saved with the rows rather than when asked for: a newer request (a sort
   * change, say) may be under way. Handed to a record the user opens, to step through the rows the way they're listed.
   */
  private displayedList?: DisplayedList

  constructor(props: DataTableProps) {
    super(props)
    this.state = {
      loading: true, // for fetching submissions data
      submissions: [],
      columns: [],
      isFullscreen: false,
      pageSize: DEFAULT_PAGE_SIZE,
      currentPage: 0,
      error: false,
      errorNumber: null,
      errorStatus: null,
      showLabels: true,
      translationIndex: 0,
      showGroupName: true,
      showHXLTags: false,
      resultsTotal: 0,
      hasNextPage: false,
      selectedRows: {},
      selectAll: false,
      lastChecked: null,
      shiftSelection: {},
      areFrozenColumnsTooWide: false,
    }
  }

  componentDidMount() {
    this.unlisteners.push(
      actions.resources.updateSubmissionValidationStatus.completed.listen(
        this.onSubmissionValidationStatusChange.bind(this),
      ),
      actions.resources.removeSubmissionValidationStatus.completed.listen(
        this.onSubmissionValidationStatusChange.bind(this),
      ),
      actions.resources.deleteSubmission.completed.listen(this.refreshSubmissions.bind(this)),
      actions.resources.duplicateSubmission.completed.listen(this.refreshSubmissions.bind(this)),
      // Note: this action is not async, so we don't need to listen for `completed`
      actions.resources.refreshTableSubmissions.listen(this.refreshSubmissions.bind(this)),
      actions.submissions.getSubmissions.completed.listen(this.onGetSubmissionsCompleted.bind(this)),
      actions.submissions.getSubmissions.failed.listen(this.onGetSubmissionsFailed.bind(this)),
      actions.submissions.bulkDeleteStatus.completed.listen(this.onBulkChangeCompleted.bind(this)),
      actions.submissions.bulkPatchStatus.completed.listen(this.onBulkChangeCompleted.bind(this)),
      actions.submissions.bulkPatchValues.completed.listen(this.onBulkChangeCompleted.bind(this)),
      actions.submissions.bulkDelete.completed.listen(this.onBulkChangeCompleted.bind(this)),
    )

    // A narrower table may no longer fit the frozen columns.
    const onWindowResize = throttle(() => this.positionFrozenColumns(), 100)
    window.addEventListener('resize', onWindowResize)
    this.unlisteners.push(() => {
      onWindowResize.cancel()
      window.removeEventListener('resize', onWindowResize)
    })
  }

  componentWillUnmount() {
    this.unlisteners.forEach((clb) => {
      clb()
    })
  }

  componentDidUpdate(prevProps: DataTableProps) {
    const prevAdditionalFields = prevProps.asset?.analysis_form_json?.additional_fields
    const newAdditionalFields = this.props.asset?.analysis_form_json?.additional_fields

    const prevActiveBulkActions = prevProps.activeBulkActions
    const newActiveBulkActions = this.props.activeBulkActions

    if (!isEqual(prevAdditionalFields, newAdditionalFields)) {
      // If additional fields have changed, it means that user has added
      // transcript or translations, thus we need to display more columns.
      this._prepColumns(this.state.submissions)
    } else if (!isEqual(prevActiveBulkActions, newActiveBulkActions)) {
      // Keep `table.tsx` focused on orchestration: utility computes which rows
      // need refresh, then this component dispatches one-row fetches.
      const submissionUuidsToRefresh = getVisibleBulkProcessingSubmissionUuidsToRefresh(
        prevActiveBulkActions || [],
        newActiveBulkActions || [],
        this.state.submissions,
      )

      this.refreshSubmissionsByUuids(submissionUuidsToRefresh)

      // If bulk actions have changed, it means they might've just gotten loaded
      // from API, and we might need to display more columns.
      this._prepColumns(this.state.submissions)
    }

    const prevTableSettings = prevProps.tableSettings
    const newTableSettings = this.props.tableSettings
    if (!isEqual(prevTableSettings[DATA_TABLE_SETTINGS.SORT_BY], newTableSettings[DATA_TABLE_SETTINGS.SORT_BY])) {
      // A new sort needs new submissions, which rebuild the columns too.
      this.refreshSubmissions()
    } else if (!isEqual(prevTableSettings, newTableSettings)) {
      // Other settings (e.g. a hidden or frozen column) only change how existing
      // data is presented, so rebuilding the columns is enough.
      this._prepColumns(this.state.submissions)
    }

    // Re-renders may change frozen columns or drop the classes added in there.
    // ReactTable renders new columns in its own update after this one, so we
    // wait a frame.
    window.requestAnimationFrame(() => this.positionFrozenColumns())
  }

  /** @param submissionRootUuids - From `getSubmissionRootUuid`, matching what bulk actions report. */
  refreshSubmissionsByUuids(submissionRootUuids: string[]) {
    if (submissionRootUuids.length === 0) {
      return
    }

    // TODO: When DataTable is migrated to a functional component, replace this
    // `dataInterface.getSubmissions` bridge with the Orval/react-query path.
    // Hooks are not available in this legacy class component.

    const uniqueSubmissionUuids = [...new Set(submissionRootUuids)]
    // Two branches because the stored shapes differ: `meta/rootUuid` keeps the `uuid:` prefix, so put it back, and
    // submissions predating that field have to be found by `_uuid` instead.
    const query = {
      $or: [
        {
          'meta/rootUuid': { $in: uniqueSubmissionUuids.map((submissionUuid) => addDefaultUuidPrefix(submissionUuid)) },
        },
        { _uuid: { $in: uniqueSubmissionUuids } },
      ],
    }

    dataInterface
      .getSubmissions(
        this.props.asset.uid,
        uniqueSubmissionUuids.length,
        0,
        [],
        [],
        `&query=${encodeURIComponent(JSON.stringify(query))}`,
      )
      .done((response: PaginatedSubmissionsResponse) => {
        this.onBulkProcessingSubmissionsRefreshCompleted(response.results)
      })
      .fail((response: FailResponse) => {
        this.notifyRowRefreshFailure(response)
      })
  }

  notifyRowRefreshFailure(response?: FailResponse) {
    // TODO: Move this failure reporting to the Orval query error handling layer
    // once this component uses hook-based data fetching.
    const now = Date.now()
    if (now - this.lastRowRefreshErrorNotifiedAt < ROW_REFRESH_ERROR_NOTIFY_COOLDOWN_MS) {
      return
    }

    this.lastRowRefreshErrorNotifiedAt = now
    notify.error(
      t('Could not refresh some processing rows. Table data may be temporarily out of date.'),
      { id: 'datatable-row-refresh-failed' },
      response?.responseText || response?.statusText || t('Bulk processing row refresh failed.'),
    )
  }

  onBulkProcessingSubmissionsRefreshCompleted(updatedSubmissions: SubmissionResponse[]) {
    if (!updatedSubmissions.length) {
      return
    }

    const submissions = [...this.state.submissions]

    updatedSubmissions.forEach((updatedSubmission) => {
      const updatedSubmissionRootUuid = getSubmissionRootUuid(updatedSubmission)
      const submissionIndex = submissions.findIndex(
        (submission) =>
          getSubmissionRootUuid(submission) === updatedSubmissionRootUuid || submission._id === updatedSubmission._id,
      )

      if (submissionIndex !== -1) {
        submissions[submissionIndex] = updatedSubmission
      }
    })

    if (isEqual(submissions, this.state.submissions)) {
      return
    }

    // Rebuild columns because new supplemental values can introduce/show
    // dynamic transcript/translation columns.
    this.setState({ submissions }, () => {
      this._prepColumns(submissions)
    })
  }

  /**
   * Makes call to endpoint to get new submissions data
   */
  fetchSubmissions(instance: ReactTableInstance) {
    const pageSize = instance.state.pageSize
    const page = instance.state.page * instance.state.pageSize
    const filter = instance.state.filtered
    let filterQueryString = ''
    // sort comes from outside react-table
    const sort = getTableSort(getSortBy(this.props.tableSettings))
    const list: DisplayedList = { start: page, sort }

    if (filter.length && this.props.asset.content?.survey) {
      const filterQuery = buildFilterQuery(this.props.asset.content?.survey, instance.state.filtered)
      if (filterQuery.queryString) {
        filterQueryString = `&query=${encodeURIComponent(filterQuery.queryString)}`
      }
      list.filterQuery = filterQuery.queryObj
    }

    const options: GetSubmissionsOptions = {
      uid: this.props.asset.uid,
      pageSize: pageSize,
      page: page,
      sort: sort,
      fields: [],
      filter: filterQueryString,
    }
    this.requestedLists.set(options, list)
    actions.submissions.getSubmissions(options)
  }

  onGetSubmissionsCompleted(
    response: PaginatedSubmissionsResponse,
    /** The parameters that the call was made with. */
    options: GetSubmissionsOptions,
  ) {
    // The action passes back the very `options` object it was called with. Other tables get the response too, e.g. one
    // that has unmounted since, so we skip what we didn't ask for.
    const list = this.requestedLists.get(options)
    if (!list) {
      return
    }

    const results = response.results
    // Without an exact count, we only know the page before has rows.
    const pageCount = getPageCount(response.count, this.state.pageSize) ?? this.state.currentPage
    const lastPage = Math.max(pageCount - 1, 0)

    if (results && results.length > 0) {
      this.displayedList = list
      this.setState(
        {
          loading: false,
          selectedRows: {},
          selectAll: false,
          submissions: results,
          resultsTotal: response.count,
          hasNextPage: response.next !== null,
        },
        () => {
          this._prepColumns(results)
        },
      )
    } else if (lastPage < this.state.currentPage && this.state.fetchInstance) {
      // We asked for a page past the end - deleting the only row of the last page
      // is enough to shrink the table. Drop to the last page there is.
      this.state.fetchInstance.onPageChange(lastPage)
    } else if (options.filter?.length) {
      // if there are no results, but there is some filtering applied, we don't
      // want to display the "no data" message
      this.setState({
        loading: false,
        selectedRows: {},
        submissions: results,
        resultsTotal: 0,
        hasNextPage: false,
      })
    } else {
      this.setState({
        error: t('This project has no submitted data. Please collect some and try again.'),
        loading: false,
      })
    }
  }

  // The table view needs to handle the following errors differently:
  // - a 500 gets its own panel in `render()`, built from the status alone
  // - anything else shows the backend's message in the middle of the table, when there is one to show
  onGetSubmissionsFailed(error: FailResponse, options: GetSubmissionsOptions) {
    // Like in `onGetSubmissionsCompleted`, it's not ours if we didn't ask for it.
    if (!this.requestedLists.has(options)) {
      return
    }

    if (error?.status) {
      this.setState({ errorNumber: error.status })

      if (error.status === 500 && error?.responseText) {
        handleApiFail(error)
      }

      if (error.status !== 500) {
        // `render()` only prints a string, so the old `responseJSON.detail` read left the table blank whenever the body
        // was keyed by field instead.
        this.setState({
          error: flattenErrorBody(error.responseJSON) || t('Error: could not load data.'),
          loading: false,
        })
      }
    }

    if (error?.statusText) {
      this.setState({ errorStatus: error.statusText })
    }
  }

  /**
   * @param {object} originalRow
   * @returns {object} one of ValidationStatusOption
   */
  getCurrentValidationStatusOption(originalRow: SubmissionResponse): ValidationStatusOption {
    const foundOption = VALIDATION_STATUS_OPTIONS.find(
      (option) => 'uid' in originalRow._validation_status && option.value === originalRow._validation_status.uid,
    )

    // If submission doesn't have a validation status, we return the no option option :)
    return foundOption || VALIDATION_STATUS_NO_OPTION
  }

  /**
   * Callback for dropdown.
   */
  onValidationStatusChange(sid: string, newValidationStatus: ValidationStatusOptionName) {
    if (newValidationStatus === ValidationStatusAdditionalName.no_status) {
      actions.resources.removeSubmissionValidationStatus(this.props.asset.uid, sid)
    } else {
      actions.resources.updateSubmissionValidationStatus(this.props.asset.uid, sid, {
        'validation_status.uid': newValidationStatus,
      })
    }
  }

  onFieldSortChange(
    fieldId: string,
    /** One of SortValues or `null` for clear value. */
    sortValue: SortValues | null,
  ) {
    tableStore.setSortBy(fieldId, sortValue)
  }

  onHideField(fieldId: string) {
    tableStore.hideField(fieldId)
  }

  onFieldFrozenChange(fieldId: string, isFrozen: boolean) {
    tableStore.setFrozenColumn(fieldId, isFrozen)
  }

  /**
   * Returns full submission objects for the currently selected rows.
   * Note: Only submissions from the currently loaded page are included, even if
   * rows from other pages are selected. This is intentional - the warning modal
   * alerts users when they've selected rows across multiple pages.
   */
  private getSelectedSubmissions(): SubmissionResponse[] {
    const selectedSubmissionIds = recordKeys(this.state.selectedRows)
    return this.state.submissions.filter((submission) => selectedSubmissionIds.includes(String(submission._id)))
  }

  /**
   * Opens a bulk processing modal for selected submissions.
   */
  private openBulkProcessingModal(fieldId: string, modalType: 'transcribe' | 'translate' | 'approve') {
    const selectedSubmissionIds = recordKeys(this.state.selectedRows)
    const selectedSubmissions = this.getSelectedSubmissions()

    // Show warning if "Select All" would process more rows than are visible on current page
    const showWarningModal = this.state.selectAll && this.hasMultiplePages()

    const commonProps = {
      fieldXpath: fieldId,
      assetUid: this.props.asset.uid,
      selectedRowsCount: selectedSubmissionIds.length,
      showWarningModal,
      selectedSubmissions,
      onSuccess: () => {
        this.setState({
          selectedRows: {},
          selectAll: false,
        })
      },
    }

    if (modalType === 'transcribe') {
      openBulkTranscriptionModal({
        ...commonProps,
        activeBulkActions: this.props.activeBulkActions || [],
      })
    } else if (modalType === 'translate') {
      openBulkTranslationModal({
        ...commonProps,
        activeBulkActions: this.props.activeBulkActions || [],
      })
    } else {
      openBulkApproveModal(commonProps)
    }
  }

  onTranscribeSelectedAudioFiles(fieldId: string) {
    this.openBulkProcessingModal(fieldId, 'transcribe')
  }

  onTranslateSelectedTranscriptions(fieldId: string) {
    this.openBulkProcessingModal(fieldId, 'translate')
  }

  onApproveSelectedSubmissions(fieldId: string) {
    this.openBulkProcessingModal(fieldId, 'approve')
  }

  /** Takes a question type or a column key. */
  _getColumnWidth(columnId: AnyRowTypeName | string) {
    return CELLS_WIDTH_OVERRIDES[columnId] || DEFAULT_DATA_CELL_WIDTH
  }

  /**
   * @param {number} maxPageRes
   * @returns {object} submission actions column for react-table
   */
  _getColumnSubmissionActions(maxPageRes: number): TableColumn | null {
    const userCanSeeEditIcon =
      this.props.asset.deployment__active &&
      (userCan(PERMISSIONS_CODENAMES.change_submissions, this.props.asset) ||
        userCanPartially(PERMISSIONS_CODENAMES.change_submissions, this.props.asset))

    const userCanSeeCheckbox =
      userCan(PERMISSIONS_CODENAMES.validate_submissions, this.props.asset) ||
      userCan(PERMISSIONS_CODENAMES.delete_submissions, this.props.asset) ||
      userCan(PERMISSIONS_CODENAMES.change_submissions, this.props.asset) ||
      userCanPartially(PERMISSIONS_CODENAMES.validate_submissions, this.props.asset) ||
      userCanPartially(PERMISSIONS_CODENAMES.delete_submissions, this.props.asset) ||
      userCanPartially(PERMISSIONS_CODENAMES.change_submissions, this.props.asset)

    if (
      userCan(PERMISSIONS_CODENAMES.validate_submissions, this.props.asset) ||
      userCan(PERMISSIONS_CODENAMES.delete_submissions, this.props.asset) ||
      userCan(PERMISSIONS_CODENAMES.change_submissions, this.props.asset) ||
      userCan(PERMISSIONS_CODENAMES.view_submissions, this.props.asset) ||
      userCanPartially(PERMISSIONS_CODENAMES.validate_submissions, this.props.asset) ||
      userCanPartially(PERMISSIONS_CODENAMES.delete_submissions, this.props.asset) ||
      userCanPartially(PERMISSIONS_CODENAMES.change_submissions, this.props.asset) ||
      userCanPartially(PERMISSIONS_CODENAMES.view_submissions, this.props.asset)
    ) {
      const pageStart = this.state.currentPage * this.state.pageSize
      const res1 = maxPageRes === 0 ? 0 : pageStart + 1
      const res2 = pageStart + maxPageRes

      // To accommodate the checkbox, icon buttons and header text.
      let columnWidth = 100
      // Six characters or more, like "100000" or "unknown".
      if (formatCount(this.state.resultsTotal).length > 5) {
        // Whenever there are more results we need a bit more space for
        // the "X results" text.
        columnWidth += 20
      }

      const elClassNames = ['rt-sub-actions', 'is-frozen']

      return {
        Header: () => (
          <div>
            <div className='table-header-results'>
              {res1} - {res2}
              <br />
              <strong>
                {formatCount(this.state.resultsTotal)} {t('results')}
              </strong>
            </div>
          </div>
        ),
        accessor: 'sub-actions',
        id: SUBMISSION_ACTIONS_ID,
        width: columnWidth,
        filterable: true, // Not filterable, but we need react-table to render TableBulkCheckbox (the filter cell override)
        sortable: false,
        resizable: false,
        headerClassName: elClassNames.join(' '),
        className: elClassNames.join(' '),
        Filter: () => {
          if (userCanSeeCheckbox) {
            return (
              <TableBulkCheckbox
                visibleRowsCount={maxPageRes}
                selectedRowsCount={recordKeys(this.state.selectedRows).length}
                totalRowsCount={this.state.resultsTotal}
                onSelectAllPages={this.bulkSelectAll.bind(this)}
                onSelectCurrentPage={this.bulkSelectAllRows.bind(this, true)}
                onClearSelection={this.bulkClearSelection.bind(this)}
              />
            )
          } else {
            // Can't return `null` here, because of `data-table` typings
            return <></>
          }
        },
        Cell: (row: CellInfo) => (
          <div className='table-submission-actions'>
            {userCanSeeCheckbox && (
              <CheckboxNew
                checked={Boolean(this.state.selectedRows[row.original._id])}
                onClick={(evt: React.MouseEvent<HTMLInputElement> | React.TouchEvent<HTMLInputElement>) => {
                  this.onRowCheckboxClick(evt, row.original._id)
                }}
                onChange={() => {}}
                disabled={
                  !(
                    userHasPermForSubmission('change_submissions', this.props.asset, row.original) ||
                    userHasPermForSubmission('delete_submissions', this.props.asset, row.original) ||
                    userHasPermForSubmission('validate_submissions', this.props.asset, row.original)
                  )
                }
              />
            )}

            {/*
            TODO: the tooltips of these two buttons appear underneath them
            causing an unnecessary space under the last table row to happen.
            Let's try to fix this one day by introducing better tooltips.
            */}
            <ActionIcon
              variant='transparent'
              tooltip={t('View')}
              iconName='view'
              size='sm'
              onClick={() => {
                this.goToSubmission(row.original)
              }}
            />

            {userCanSeeEditIcon && userHasPermForSubmission('change_submissions', this.props.asset, row.original) && (
              <ActionIcon
                variant='transparent'
                tooltip={t('Edit')}
                iconName='edit'
                size='sm'
                onClick={() => {
                  this.launchEditSubmission(row.original._id)
                }}
              />
            )}
          </div>
        ),
      }
    }

    return null
  }

  /**
   * @returns {object} validation status column for react-table
   */
  _getColumnValidation(): TableColumn {
    const elClassNames = ['rt-status']
    if (getFieldSortValue(this.props.tableSettings, VALIDATION_STATUS_ID_PROP) !== null) {
      elClassNames.push('is-sorted')
    }

    return {
      Header: () => (
        <div className='column-header-wrapper'>
          <TableColumnSortDropdown
            fieldId={VALIDATION_STATUS_ID_PROP}
            sortValue={getFieldSortValue(this.props.tableSettings, VALIDATION_STATUS_ID_PROP)}
            onSortChange={this.onFieldSortChange.bind(this)}
            onHide={this.onHideField.bind(this)}
            isFieldFrozen={isFieldFrozen(this.props.tableSettings, VALIDATION_STATUS_ID_PROP)}
            onFrozenChange={this.onFieldFrozenChange.bind(this)}
            additionalTriggerContent={<span className='column-header-title'>{t('Validation')}</span>}
          />
        </div>
      ),
      sortable: false,
      accessor: VALIDATION_STATUS_ID_PROP,
      id: VALIDATION_STATUS_ID_PROP,
      width: this._getColumnWidth(VALIDATION_STATUS_ID_PROP),
      className: elClassNames.join(' '),
      headerClassName: elClassNames.join(' '),
      Filter: ({ filter, onChange }) => {
        const currentOption: ValidationStatusOption =
          VALIDATION_STATUS_OPTIONS.find((item) => item.value === filter?.value) || VALIDATION_STATUS_SHOW_ALL_OPTION

        return (
          <ValidationStatusDropdown
            onChange={(newValue) => {
              // For `show_all` option we need to pass empty string
              if (newValue === ValidationStatusAdditionalName.show_all) {
                onChange('')
              } else {
                onChange(newValue)
              }
            }}
            currentValue={currentOption}
            isForHeaderFilter
          />
        )
      },
      Cell: (row: CellInfo) => (
        <ValidationStatusDropdown
          onChange={(newValue) => {
            this.onValidationStatusChange(row.original._id, newValue)
          }}
          currentValue={this.getCurrentValidationStatusOption(row.original)}
          isDisabled={
            !userHasPermForSubmission(PERMISSIONS_CODENAMES.validate_submissions, this.props.asset, row.original)
          }
        />
      ),
    }
  }

  /**
   * Builds and gathers all necessary react-table data and stores in state.
   */
  _prepColumns(data: SubmissionResponse[]) {
    const { columns: allColumns, legacyAttachmentPathsByColumn } = getAllDataColumnsWithAliases(
      this.props.asset,
      data,
      this.props.activeBulkActions,
    )

    // Getters fall back to defaults, so a reset setting is undone here too.
    const translationIndex = getTranslationIndex(this.props.tableSettings)
    const showLabels = translationIndex > -1
    const showGroupName = getShowGroupName(this.props.tableSettings)
    const showHXLTags = getShowHXLTags(this.props.tableSettings)
    const maxPageRes = Math.min(this.state.pageSize, this.state.submissions.length)

    // Define the columns array.
    // NOTE: we don't sort this list - the data columns are already in the right
    // order, as `getAllDataColumns` applies it (see `orderColumns`). All we do
    // here is prepend the two columns that exist in Data Table alone.
    let columnsToRender: Array<TableColumn> = []

    const columnSubmissionActions = this._getColumnSubmissionActions(maxPageRes)
    if (columnSubmissionActions) {
      columnsToRender.push(columnSubmissionActions)
    }

    const columnValidation = this._getColumnValidation()
    if (columnValidation) {
      columnsToRender.push(columnValidation)
    }

    const survey = this.props.asset.content?.survey
    // TODO: write some code that will get the choices for `select_x_from_file`
    // from the file. It needs to first load the file and then parse the content
    // so it's quite the task :)
    const choices: SurveyChoice[] = this.props.asset.content?.choices || []

    const findRowForColumn = buildColumnRowFinder(survey ?? [])

    allColumns.forEach((key: string) => {
      const q: SurveyRow | undefined = findRowForColumn(key)
      const rootParentGroup: string | undefined = key.includes('/') ? key.split('/')[0] : undefined

      if (q && q.type === GROUP_TYPES_BEGIN.begin_repeat) {
        return false
      }

      const elClassNames = []

      if (getFieldSortValue(this.props.tableSettings, key) !== null) {
        elClassNames.push('is-sorted')
      }

      let columnIcon: React.DetailedReactHTMLElement<{}, HTMLElement> | null = null
      if (q && q.type) {
        columnIcon = renderQuestionTypeIcon(q.type)
      }
      columnsToRender.push({
        Header: () => {
          const columnName = getColumnLabel(
            this.props.asset,
            key,
            this.state.showGroupName,
            this.state.translationIndex,
          )

          let columnHXLTags = null
          if (this.props.asset.content?.survey) {
            columnHXLTags = getColumnHXLTags(this.props.asset.content?.survey, key)
          }

          return (
            <div className='column-header-wrapper'>
              <TableColumnSortDropdown
                fieldId={key}
                isAudioQuestionColumn={q?.type === QUESTION_TYPES.audio.id}
                isTranscriptColumn={getSupplementalPathParts(key).type === 'transcript'}
                isTranslationColumn={getSupplementalPathParts(key).type === 'translation'}
                sortValue={getFieldSortValue(this.props.tableSettings, key)}
                onSortChange={this.onFieldSortChange.bind(this)}
                onHide={this.onHideField.bind(this)}
                isFieldFrozen={isFieldFrozen(this.props.tableSettings, key)}
                onFrozenChange={this.onFieldFrozenChange.bind(this)}
                onTranscribeSelectedAudioFiles={this.onTranscribeSelectedAudioFiles.bind(this)}
                onTranslateSelectedTranscriptions={this.onTranslateSelectedTranscriptions.bind(this)}
                onApproveSelectedSubmissions={this.onApproveSelectedSubmissions.bind(this)}
                userCanChangeSubmissions={
                  userCan(PERMISSIONS_CODENAMES.change_submissions, this.props.asset) ||
                  userCanPartially(PERMISSIONS_CODENAMES.change_submissions, this.props.asset)
                }
                hasRowsSelected={this.state.selectAll || recordKeys(this.state.selectedRows).length !== 0}
                hasAnyTranscribableAudio={hasAnyTranscribableAudio(this.getSelectedSubmissions(), key)}
                hasAnyTranslatableTranscript={hasAnyTranslatableTranscript(this.getSelectedSubmissions(), key)}
                hasAnyUnacceptedAutomaticContent={hasAnyUnacceptedAutomaticContent(this.getSelectedSubmissions(), key)}
                additionalTriggerContent={
                  <span className='column-header-title' title={columnName}>
                    {columnIcon}
                    {columnName}
                  </span>
                }
              />
              {this.state.showHXLTags && columnHXLTags && (
                <span className='column-header-hxl-tags' title={columnHXLTags}>
                  {columnHXLTags}
                </span>
              )}
            </div>
          )
        },
        id: key,
        accessor: (row) => selectNestedRow(row, key, rootParentGroup),
        question: q,
        legacyAttachmentPaths: legacyAttachmentPathsByColumn.get(key),
        // This (and the Filter itself) will be set below (we do it separately,
        // because we need to do it for all the columns, not only the ones in
        // this loop)
        filterable: false,
        // Filter
        sortable: false,
        className: elClassNames.join(' '),
        headerClassName: elClassNames.join(' '),
        // Metadata columns have no question, so they use their key.
        width: this._getColumnWidth(q?.type ?? key),
        Cell: (row: CellInfo) => (
          <DataTableCell
            asset={this.props.asset}
            submissionData={row.original}
            columnKey={key}
            columnValue={row.value}
            submissionIndex={row.index}
            legacyAttachmentPaths={legacyAttachmentPathsByColumn.get(key)}
            question={q}
            choices={choices}
            showGroupName={this.state.showGroupName}
            translationIndex={this.state.translationIndex}
            submissionCount={this.state.submissions.length}
            isBulkProcessingInProgress={isBulkProcessingCellInProgress(
              this.props.activeBulkActions || [],
              row.original,
              key,
            )}
          />
        ),
      })

      return false
    })

    // NOTE: frozen columns stay where they are on the list, they are being
    // moved to the beginning of table using CSS styling.
    const frozenColumns = getFrozenColumns(this.props.tableSettings)

    columnsToRender.forEach((col: TableColumn) => {
      const columnQuestion = col.question

      // We set filters here, so they apply for all columns
      if (isTableColumnFilterableByDropdown(columnQuestion?.type)) {
        col.filterable = true
        // Attach column-specific data to the column object so TableDropdownFilter
        // can read it from the column prop that React-Table passes in
        col.choices = choices
        col.selectFromListName = columnQuestion?.select_from_list_name
        col.translationIndex = translationIndex
        col.Filter = TableDropdownFilter
      } else if (isTableColumnFilterableByTextInput(columnQuestion?.type, col.id)) {
        col.filterable = true
        col.Filter = TableTextFilter
      }

      if (frozenColumns.includes(col.id)) {
        col.className = cx('is-frozen', col.className)
        col.headerClassName = cx('is-frozen', col.headerClassName)
      }

      // Ensure frozen columns stay correctly aligned to the left, even after
      // scrolling or reloads. Header and filter cells use `headerStyle`.
      if (col.className?.includes('is-frozen')) {
        col.style = { ...col.style, left: this.frozenLeftRef }
        col.headerStyle = { ...col.headerStyle, left: this.frozenLeftRef }
      }
    })

    // Frozen and checkbox columns always stay, see `isFieldVisible`.
    columnsToRender = columnsToRender.filter((el) => !el.id || isFieldVisible(this.props.tableSettings, el.id))

    // Only the last frozen column (the checkbox one if none) gets the border and
    // shadow. CSS `order` keeps list order, so last here is last on screen.
    const lastFrozenColumn = [...columnsToRender].reverse().find((col) => col.className?.includes('is-frozen'))
    if (lastFrozenColumn) {
      lastFrozenColumn.className = cx(lastFrozenColumn.className, 'is-last-frozen')
      lastFrozenColumn.headerClassName = cx(lastFrozenColumn.headerClassName, 'is-last-frozen')
    }

    this.setState({
      columns: columnsToRender,
      translationIndex: translationIndex,
      showLabels: showLabels,
      showGroupName: showGroupName,
      showHXLTags: showHXLTags,
    })
  }

  toggleFullscreen() {
    this.setState({ isFullscreen: !this.state.isFullscreen })
  }

  onSubmissionValidationStatusChange(result: ValidationStatusResponse, sid: string) {
    if (sid) {
      const subIndex = this.state.submissions.findIndex((x) => x._id === Number.parseInt(sid))
      if (typeof subIndex !== 'undefined' && this.state.submissions[subIndex]) {
        const newData = this.state.submissions
        newData[subIndex]._validation_status = result || {}
        this.setState({ submissions: newData }, () => {
          this._prepColumns(newData)
        })
      }
    }
  }

  refreshSubmissions() {
    if (this.state.fetchInstance) {
      this.fetchSubmissions(this.state.fetchInstance)
    }
  }

  /** Uses `fetchData` but with past instance. */
  fetchDataForCurrentInstance() {
    if (this.state.fetchState && this.state.fetchInstance) {
      this.fetchData(this.state.fetchState, this.state.fetchInstance)
    }
  }

  /** Function for `react-table` for fetching data. */
  fetchData(tableState: ReactTableState, tableInstance: ReactTableInstance) {
    this.setState({
      loading: true,
      pageSize: tableInstance.state.pageSize,
      currentPage: tableInstance.state.page,
      fetchState: tableState,
      fetchInstance: tableInstance,
    })
    this.fetchSubmissions(tableInstance)
  }

  /** Opens the record in a modal over the table, which stays as it is underneath. */
  goToSubmission(submission: SubmissionResponse) {
    const list = this.displayedList
    const listPosition = list && {
      filterQuery: list.filterQuery,
      sort: list.sort,
      index: list.start + this.state.submissions.indexOf(submission),
    }

    goToSubmission(this.props.asset.uid, getSubmissionRootUuid(submission), {
      state: { asModal: true, listPosition },
    })
  }

  showTableColumnsOptionsModal() {
    // The modal closes itself once its own save resolves (see `TableSettings`).
    openTableSettingsModal({
      asset: this.props.asset,
    })
  }

  launchEditSubmission(sid: string) {
    enketoHandler.openSubmission(this.props.asset.uid, sid, EnketoActions.edit)
  }

  /**
   * Handles row checkbox selection for bulk actions.
   */
  onRowCheckboxClick(evt: React.MouseEvent<HTMLInputElement> | React.TouchEvent<HTMLInputElement>, sid: string) {
    const isChecked = evt.currentTarget.checked
    const isShiftKeyPressed = Boolean(evt.shiftKey)

    const { selectedRows, lastChecked, shiftSelection } = this.state

    if (isChecked) {
      const updatedSelectedRows = { ...selectedRows, [sid]: true }
      let updatedShiftSelection = {
        ...shiftSelection,
        [sid]: isShiftKeyPressed,
      }

      // Handles range selection of checkboxes if the shift key is held down
      // for both start and end values
      if (isShiftKeyPressed && lastChecked && selectedRows[lastChecked] && shiftSelection[lastChecked]) {
        const [start, end] = [lastChecked, sid].map(Number)
        for (let i = Math.min(start, end); i <= Math.max(start, end); i++) {
          updatedSelectedRows[i] = true
          // Instead of delete, use object destructuring to remove the key
          const { [i]: _removed, ...rest } = updatedShiftSelection
          updatedShiftSelection = rest
        }
      }
      this.setState({
        selectedRows: updatedSelectedRows,
        lastChecked: isChecked ? sid : null,
        selectAll: false,
        shiftSelection: updatedShiftSelection,
      })
    } else {
      const { [sid]: _, ...updatedSelectedRows } = selectedRows
      this.setState({
        selectedRows: updatedSelectedRows,
        lastChecked: null,
        selectAll: false,
      })
    }
  }

  /** Whether the list has rows outside the page on display. */
  hasMultiplePages() {
    return this.state.currentPage > 0 || this.state.hasNextPage
  }

  /**
   * Handles whole page bulk checkbox change
   */
  bulkSelectAllRows(isChecked: boolean) {
    let s = this.state.selectedRows
    this.state.submissions.forEach((r) => {
      if (isChecked) {
        s[r._id] = true
      } else {
        // Instead of delete, use object destructuring to remove the key
        const { [r._id]: _removed, ...rest } = s
        s = rest
      }
    })

    // If the entirety of the results has been selected, selectAll should be true
    // Useful when the # of results is smaller than the page size.
    const scount = recordKeys(s).length

    if (scount === this.state.submissions.length && !this.hasMultiplePages()) {
      this.setState({
        selectedRows: s,
        selectAll: true,
      })
    } else {
      this.setState({
        selectedRows: s,
        selectAll: false,
      })
    }
  }

  onBulkChangeCompleted() {
    this.fetchDataForCurrentInstance()
  }

  /**
   * Handles all pages bulk change
   */
  bulkSelectAll() {
    // make sure all rows on current page are selected
    const s = this.state.selectedRows
    this.state.submissions.forEach((r) => {
      s[r._id] = true
    })

    this.setState({
      selectedRows: s,
      selectAll: true,
    })
  }

  bulkClearSelection() {
    this.setState({ selectAll: false, selectedRows: {} })
  }

  renderBulkSelectUI() {
    if (!this.state.submissions.length) {
      return false
    }

    return (
      <bem.TableMeta>
        <TableBulkOptions
          asset={this.props.asset}
          data={this.state.submissions}
          pageSize={this.state.pageSize}
          hasMultiplePages={this.hasMultiplePages()}
          selectedRows={this.state.selectedRows}
          selectedAllPages={this.state.selectAll}
          fetchState={this.state.fetchState}
          onClearSelection={this.bulkClearSelection.bind(this)}
        />
      </bem.TableMeta>
    )
  }

  // NOTE: Please avoid calling `setState` inside scroll callback, as it causes
  // a noticeable lag.
  onTableScroll(evt: React.UIEvent<HTMLElement>) {
    const eventTarget = evt.target as HTMLElement

    // We need this check, because when scrolling vertically, the scrollLeft
    // property is always `0` (which seems like a browser bug).
    if (this.tableScrollTop === eventTarget.scrollTop) {
      this.positionFrozenColumns()
    } else {
      this.tableScrollTop = eventTarget.scrollTop
    }
  }

  /** Keeps frozen columns in place while scrolling, unless they are too wide. */
  positionFrozenColumns() {
    const tableEl = $('.ReactTable .rt-table')[0]
    if (!tableEl) {
      return
    }

    const $frozenColumnCells = $('.ReactTable .rt-tr .is-frozen')
    const frozenWidth = $('.ReactTable .rt-thead.-header .is-frozen')
      .toArray()
      .reduce((sum, el) => sum + el.offsetWidth, 0)
    // Too wide frozen columns would cover everything, so we let them scroll
    // like regular ones.
    const isPinned = frozenWidth <= tableEl.clientWidth * MAX_FROZEN_WIDTH_RATIO
    const left = isPinned && tableEl.scrollLeft > 0 ? tableEl.scrollLeft : 0

    $frozenColumnCells.toggleClass('is-scrolled-horizontally', left >= 1)
    $frozenColumnCells.toggleClass('is-unpinned', !isPinned)
    $frozenColumnCells.css({ left: left })

    // Save the reference position for the frozen column's left offset.
    this.frozenLeftRef = left

    // Only on change, as this runs on every scroll.
    if (this.state.areFrozenColumnsTooWide === isPinned) {
      this.setState({ areFrozenColumnsTooWide: !isPinned })
    }
  }

  render() {
    if (this.state.errorNumber === 500) {
      let supportMessage = t(
        'Please try again later, or [contact the support team](##SUPPORT_URL##) if this happens repeatedly.',
      )
      const supportUrl = getSupportUrl()
      if (supportUrl) {
        supportMessage = supportMessage.replace('##SUPPORT_URL##', supportUrl)
      } else {
        supportMessage = supportMessage.replace(/\[(.+)]\(##SUPPORT_URL##\)/, '$1')
      }
      return (
        <bem.FormView m='ui-panel'>
          <CenteredMessage
            message={
              <div>
                <h2>{t('Oops! Something went wrong on our end.')}</h2>
                <div>
                  <Markdown>{supportMessage}</Markdown>
                </div>
                <br />
                <div>
                  {t('Response details:')} {`${this.state.errorNumber} ${this.state.errorStatus}`}
                </div>
              </div>
            }
          />
        </bem.FormView>
      )
    }

    if (typeof this.state.error === 'string') {
      return (
        <bem.FormView m='ui-panel'>
          <CenteredMessage message={this.state.error} />
        </bem.FormView>
      )
    }

    const pages = getKnownPageCount(
      this.state.resultsTotal,
      this.state.pageSize,
      this.state.currentPage,
      this.state.hasNextPage,
    )

    const tableClasses = ['-highlight']
    if (this.state.showHXLTags) {
      tableClasses.push('has-hxl-tags-visible')
    }

    const formViewModifiers = ['table']
    if (this.state.isFullscreen) {
      formViewModifiers.push('fullscreen')
    }
    return (
      <bem.FormView m={formViewModifiers}>
        <Stack gap='sm' className='table-banner-container'>
          <LimitNotifications />
          <BulkProcessingBanner
            assetUid={this.props.asset.uid}
            currentUsername={this.props.currentUsername}
            activeBulkActions={this.props.activeBulkActions || []}
            hasActiveBulkActionsCreatedByCurrentUser={Boolean(this.props.hasActiveBulkActionsCreatedByCurrentUser)}
          />
          {this.state.areFrozenColumnsTooWide && (
            <Alert type='warning' iconName='warning'>
              {t(
                "Frozen fields don't fit in the table, so they scroll with the other fields. Make the window wider or unfreeze some fields.",
              )}
            </Alert>
          )}
        </Stack>

        <bem.FormView__group m={['table-header', this.state.loading ? 'table-loading' : 'table-loaded']}>
          {/*
            Open to everyone - this is the only way back for a session-only user
            who hid a field, as its column header went away with the column.
          */}
          <ColumnsHideDropdown
            asset={this.props.asset}
            submissions={this.state.submissions}
            bulkActions={this.props.activeBulkActions || []}
            showGroupName={this.state.showGroupName}
            translationIndex={this.state.translationIndex}
          />

          {this.renderBulkSelectUI()}

          <bem.FormView__item m='table-buttons'>
            <Button
              type='text'
              size='m'
              startIcon='expand'
              onClick={this.toggleFullscreen.bind(this)}
              tooltip={t('Toggle fullscreen')}
              tooltipPosition='right'
            />

            <Button
              type='text'
              size='m'
              startIcon='settings'
              onClick={this.showTableColumnsOptionsModal.bind(this)}
              tooltip={t('Display options')}
              tooltipPosition='right'
            />
          </bem.FormView__item>
        </bem.FormView__group>
        <AudioDurationsProvider
          assetUid={this.props.asset.uid}
          submissions={this.state.submissions}
          visibleAudioXpaths={getVisibleAudioXpaths(this.state.columns)}
        >
          <ReactTable
            data={this.state.submissions}
            columns={this.state.columns}
            onResizedChange={() => this.positionFrozenColumns()}
            defaultPageSize={DEFAULT_PAGE_SIZE}
            PaginationComponent={TablePagination}
            pageSizeOptions={[10, 30, 50, 100, 200, 500]}
            minRows={0}
            className={tableClasses.join(' ')}
            pages={pages}
            manual
            onFetchData={this.fetchData.bind(this)}
            loading={this.state.loading}
            previousText={
              <React.Fragment>
                <i className='k-icon k-icon-caret-left' />
                {t('Prev')}
              </React.Fragment>
            }
            nextText={
              <React.Fragment>
                {t('Next')}
                <i className='k-icon k-icon-caret-right' />
              </React.Fragment>
            }
            loadingText={<LoadingSpinner />}
            noDataText={t('Your filters returned no submissions.')}
            pageText={t('Page')}
            ofText={t('of')}
            rowsText={t('rows')}
            // Without an exact count, the footer can't tell how many pages there are.
            getPaginationProps={() =>
              isExactCount(this.state.resultsTotal) ? {} : { ofText: '', renderTotalPagesCount: () => null }
            }
            getTableProps={() => {
              return {
                onScroll: this.onTableScroll.bind(this),
              }
            }}
            filterable
            // Enables RTL support in table cells
            getTdProps={() => {
              return { dir: 'auto' }
            }}
          />
        </AudioDurationsProvider>
      </bem.FormView>
    )
  }
}
