import { useState } from 'react'

import { Text } from '@mantine/core'
import { Group } from '@mantine/core'
import { IconSearch } from '@tabler/icons-react'
import { keepPreviousData } from '@tanstack/react-query'
import prettyBytes from 'pretty-bytes'
import { Link } from 'react-router-dom'
import UniversalTable, { DEFAULT_PAGE_SIZE, type UniversalTableColumn } from '#/UniversalTable'
import { formatCount } from '#/api/limitedCount'
import type { CustomAssetUsage } from '#/api/models/customAssetUsage'
import type { ErrorDetail } from '#/api/models/errorDetail'
import type { OrganizationsAssetUsageListParams } from '#/api/models/organizationsAssetUsageListParams'
import {
  getOrganizationsAssetUsageListQueryKey,
  useOrganizationsAssetUsageList,
} from '#/api/react-query/user-team-organization-usage'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import DebouncedTextInput from '#/components/common/DebouncedTextInput'
import KoboIcon from '#/components/common/KoboIcon'
import Alert from '#/components/common/alert'
import AssetStatusBadge from '#/components/common/assetStatusBadge'
import { MIN_SEARCH_PHRASE_LENGTH, TOO_SHORT_SEARCH_WARNING } from '#/components/common/searchPhrase.constants'
import type { ProjectFieldDefinition } from '#/projects/projectViews/constants'
import type { ProjectsTableOrder } from '#/projects/projectsTable/projectsTable'
import SortableProjectColumnHeader from '#/projects/projectsTable/sortableProjectColumnHeader'
import { ROUTES } from '#/router/routerConstants'
import { convertSecondsToMinutes, notify } from '#/utils'
import styles from './usageProjectBreakdown.module.scss'
import { useBillingPeriod } from './useBillingPeriod'

const ProjectBreakdown = () => {
  const [organization] = useOrganizationAssumed()
  const { intervalLabel } = useBillingPeriod()
  const [order, setOrder] = useState<ProjectsTableOrder>({})
  const [searchPhrase, setSearchPhrase] = useState('')
  const [pagination, setPagination] = useState({
    limit: DEFAULT_PAGE_SIZE,
    start: 0,
  })

  const trimmedSearchPhrase = searchPhrase.trim()
  const isSearchPhraseTooShort = trimmedSearchPhrase.length > 0 && trimmedSearchPhrase.length < MIN_SEARCH_PHRASE_LENGTH
  const appliedSearchPhrase = isSearchPhraseTooShort ? '' : trimmedSearchPhrase

  function getQueryParams() {
    // TODO: align props with backend pagination params to simplify away this helper
    const queryParams: OrganizationsAssetUsageListParams = { ...pagination }
    if (order.direction && order.fieldName) {
      const orderPrefix = order.direction === 'descending' ? '-' : ''
      const fieldName = order.fieldName === 'status' ? '_deployment_status' : order.fieldName
      queryParams.ordering = orderPrefix + fieldName
    }
    if (appliedSearchPhrase) {
      queryParams.q = appliedSearchPhrase
    }
    return queryParams
  }

  const queryResult = useOrganizationsAssetUsageList(organization.id, getQueryParams(), {
    query: {
      queryKey: getOrganizationsAssetUsageListQueryKey(organization.id, getQueryParams()),
      placeholderData: keepPreviousData,
    },
  })

  const projectsCount = queryResult.data?.status === 200 ? queryResult.data.data.count : undefined
  const usageName: ProjectFieldDefinition = {
    name: 'name',
    label:
      projectsCount === undefined || projectsCount === 'unknown'
        ? t('Projects')
        : t('##count## Projects').replace('##count##', formatCount(projectsCount)),
    apiFilteringName: 'name',
    apiOrderingName: 'name',
    availableConditions: [],
  }
  const usageStatus: ProjectFieldDefinition = {
    name: 'status',
    label: 'Status',
    apiFilteringName: '_deployment_status',
    apiOrderingName: '_deployment_status',
    availableConditions: [],
  }

  const updateOrder = (newOrder: ProjectsTableOrder) => {
    setOrder(newOrder)
  }

  const updateSearchPhrase = (newSearchPhrase: string) => {
    setSearchPhrase(newSearchPhrase)
    setPagination((currentPagination) => ({ ...currentPagination, start: 0 }))
  }

  function onSearchKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key !== 'Enter') {
      return
    }

    const enteredPhrase = event.currentTarget.value.trim()
    if (enteredPhrase.length > 0 && enteredPhrase.length < MIN_SEARCH_PHRASE_LENGTH) {
      notify.warning(TOO_SHORT_SEARCH_WARNING)
    }
  }

  const emptyMessage = appliedSearchPhrase
    ? t('No projects match "##SEARCH_PHRASE##"').replace('##SEARCH_PHRASE##', appliedSearchPhrase)
    : t('There are no projects to display.')

  const columns: Array<UniversalTableColumn<CustomAssetUsage>> = [
    {
      key: 'asset_name',
      label: (
        <SortableProjectColumnHeader
          styling={false}
          field={usageName}
          orderableFields={['name', 'status']}
          order={order}
          onChangeOrderRequested={updateOrder}
          fixedWidth
        />
      ),
      size: 100,
      cellFormatter: (data: CustomAssetUsage) => {
        const assetParts = data.asset.split('/')
        const uid = assetParts[assetParts.length - 2]

        return (
          <Link className={styles.link} to={ROUTES.FORM_SUMMARY.replace(':uid', uid)}>
            {data.asset__name}
          </Link>
        )
      },
    },
    {
      key: 'submissions_current',
      label: t('Submissions'),
      size: 100,
      cellFormatter: (data: CustomAssetUsage) => data.submission_count_current_period,
    },
    {
      key: 'storage',
      label: t('File storage'),
      size: 100,
      cellFormatter: (data: CustomAssetUsage) => prettyBytes(data.storage_bytes),
    },
    {
      key: 'transcript_minutes',
      label: t('Transcript minutes'),
      size: 100,
      cellFormatter: (data: CustomAssetUsage) =>
        convertSecondsToMinutes(data.nlp_usage_current_period.total_nlp_asr_seconds).toLocaleString(),
    },
    {
      key: 'translation_characters',
      label: t('Translation characters'),
      size: 100,
      cellFormatter: (data: CustomAssetUsage) => data.nlp_usage_current_period.total_nlp_mt_characters.toLocaleString(),
    },
    {
      key: 'llm_requests',
      label: t('Automatic analysis requests'),
      size: 100,
      cellFormatter: (data: CustomAssetUsage) => data.nlp_usage_current_period.total_nlp_llm_requests.toLocaleString(),
    },
    {
      key: 'staus',
      label: (
        <SortableProjectColumnHeader
          styling={false}
          field={usageStatus}
          orderableFields={['name', 'status']}
          order={order}
          onChangeOrderRequested={updateOrder}
          fixedWidth
        />
      ),
      size: 100,
      cellFormatter: (data: CustomAssetUsage) => <AssetStatusBadge deploymentStatus={data.deployment_status} />,
    },
  ]

  return (
    <div className={styles.root}>
      {/* Margin bottom to match the padding top of parent */}
      <Group justify='space-between' mb='md'>
        <Text>
          {t('Track usage for the current ##INTERVAL## across your projects').replace('##INTERVAL##', intervalLabel)}
        </Text>
        <DebouncedTextInput
          value={searchPhrase}
          onChange={updateSearchPhrase}
          onKeyDown={onSearchKeyDown}
          placeholder={t('Search projects')}
          leftSection={<KoboIcon icon={IconSearch} size='sm' />}
          aria-label={t('Search projects')}
          w={260}
        />
      </Group>
      {queryResult.isError ? (
        /*
         * `UniversalTable` renders nothing without a successful response, so the table would otherwise just disappear.
         * A rejected search phrase is the likeliest cause here (the backend parses `q` as a boolean query), and the
         * specifics already arrive in a toast.
         */
        <Alert type='error'>
          {appliedSearchPhrase
            ? t('Could not search the projects list. Try a different phrase.')
            : t('Could not load the projects list.')}
        </Alert>
      ) : (
        <UniversalTable<CustomAssetUsage, ErrorDetail>
          pagination={pagination}
          setPagination={setPagination}
          queryResult={queryResult}
          columns={columns}
          emptyMessage={emptyMessage}
        />
      )}
    </div>
  )
}

export default ProjectBreakdown
