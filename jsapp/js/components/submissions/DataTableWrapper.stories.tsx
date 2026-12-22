// Note:
// After extensive experimentation, we found it is practically impossible to have Storybook Docs serve different assets
// (or submissions) for different stories in this file. Storybook's args/controls system, MSW handler registration,
// and Docs rendering pipeline all conspire to make per-story API mocks unreliable or outright broken. Docs view will
// often reuse the same args, reset objects, or ignore per-story MSW handlers, leading to/ asset/submission mismatches
// or default/empty data. This file is intentionally minimal and focused to avoid these problems.

import { Box } from '@mantine/core'
import type { Decorator } from '@storybook/react'
import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { http, HttpResponse } from 'msw'
import React, { useEffect } from 'react'
import { reactRouterParameters, withRouter } from 'storybook-addon-remix-react-router'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import subscriptionStore from '#/account/subscriptionStore'
import { actions } from '#/actions'
import { endpoints } from '#/api.endpoints'
import { ActionIdEnum } from '#/api/models/actionIdEnum'
import { BulkActionResponseStatusEnum } from '#/api/models/bulkActionResponseStatusEnum'
import { BulkActionSubmissionStatusResponseStatusEnum } from '#/api/models/bulkActionSubmissionStatusResponseStatusEnum'
import type { UserAssetSettingsSettings } from '#/api/models/userAssetSettingsSettings'
import {
  getAssetsRetrieveMockHandler,
  getAssetsRetrieveResponseMock,
} from '#/api/react-query/manage-projects-and-library-content/msw'
import { getAssetsAdvancedFeaturesBulkActionsRetrieveResponseMock } from '#/api/react-query/survey-data/msw'
import { getMeAssetSettingsRetrieveUrl } from '#/api/react-query/user-team-organization-usage'
import {
  getMeAssetSettingsRetrieveMockHandler,
  getMeAssetSettingsRetrieveResponseMock,
  getMeAssetSettingsUpdateMockHandler,
  getMeAssetSettingsUpdateResponseMock,
} from '#/api/react-query/user-team-organization-usage/msw'
import { QuestionTypeName } from '#/constants'
import assetDataFactory from '#/endpoints/assetData.factory'
import assetDataMock from '#/endpoints/assetData.mocks'
import bulkActionsMock from '#/endpoints/bulkActions.mocks'
import meMock from '#/endpoints/me.mocks'
import organizationMock from '#/endpoints/organization.mocks'
import * as organizationServiceUsageFactory from '#/endpoints/organizationServiceUsage.factory'
import organizationServiceUsageMock from '#/endpoints/organizationServiceUsage.mocks'
import subscriptionMock from '#/endpoints/subscription.mocks'
import { seedEnvStore } from '#/envStore.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import { ROUTES } from '#/router/routerConstants'
import { withBulkProcessingBannerSessionReset } from './BulkProcessingBannerStoriesUtils'
import DataTableWrapper from './DataTableWrapper'
import { DATA_TABLE_DISPLAY_TYPE } from './tableStore'

// Orval-generated Asset and legacy AssetResponse have minor structural differences.
// Remaining differences are intentional (backward compatibility in legacy type):
// - Optional fields (date_created, date_modified) marked optional for POST/PATCH, always present in GET
// - summary.name_quality has all optional properties for flexibility
// - files structure has minor type differences that don't affect runtime
//
// These casts are safe because both types represent the same runtime data structure
import type { AssetResponse } from '#/dataInterface'

// Storybook preview root does not have a fixed height by default, which breaks flexbox stretching for table header
// cells. By adding a wrapper with a fixed height to the story, we ensure that `.rt-tr` and `.rt-th` flex children can
// stretch to fill the row height — just like in the real UI.
const fixedHeightDecorator: Decorator = (Story) => <Box h={480}>{Story()}</Box>

// Decorator to show the LimitNotifications banner in stories.
// The banner has a guard chain: it only shows if subscriptionStore.isInitialised is true.
// Problem: the store is a MobX singleton that normally gets filled via jQuery AJAX,
// but MSW (our Storybook mock layer) only intercepts fetch calls, not jQuery.
// Solution: manually populate the store on mount and clean up on unmount.
// Only add this decorator to stories that need to show limit banners.
const initializeSubscriptionStoreDecorator: Decorator = (Story) => {
  useEffect(() => {
    subscriptionStore.isInitialised = true
    subscriptionStore.isPending = false
    subscriptionStore.activeSubscriptions = [
      {
        id: 'sub_mock123',
        status: 'active',
        items: [
          {
            id: 'si_mock123',
            quantity: 1,
            price: {
              id: 'price_mock123',
              nickname: 'Community Plan Monthly',
              currency: 'usd',
              type: 'recurring',
              unit_amount: 0,
              human_readable_price: '$0',
              active: true,
              recurring: {
                interval: 'month',
                aggregate_usage: 'sum',
                interval_count: 1,
                usage_type: 'licensed',
              },
              metadata: {},
              transform_quantity: null,
              product: {
                id: 'prod_mock123',
                name: 'Community Plan',
                description: 'Community plan for small teams',
                type: 'service',
                metadata: {
                  product_type: 'plan',
                },
              },
            },
          },
        ],
      } as any, // Type assertion since we're manually setting MobX store
    ]
    subscriptionStore.planResponse = subscriptionStore.activeSubscriptions.filter(
      (sub) => sub.items[0]?.price.product.metadata?.product_type === 'plan',
    )
    subscriptionStore.addOnsResponse = []
    subscriptionStore.canceledPlans = []

    // Cleanup is important: subscriptionStore is a singleton, so if we don't reset it
    // when navigating away, the next story inherits this state (showing the banner when it shouldn't).
    return () => {
      subscriptionStore.isInitialised = false
      subscriptionStore.isPending = false
      subscriptionStore.activeSubscriptions = []
      subscriptionStore.planResponse = []
      subscriptionStore.addOnsResponse = []
      subscriptionStore.canceledPlans = []
    }
  }, [])

  return Story()
}

// Decorator to set the hash for the current asset UID, so that (deprecated) `getCurrentPath` works.
// This replaces the previous loader. It reads the UID from the story's args.asset.uid (if present).
// This ensures each story sets the correct hash for its asset, regardless of which asset is used.
const setAssetHashDecorator: Decorator = (Story, context) => {
  const args = context.args as { asset?: AssetResponse }
  const assetUid = args.asset?.uid
  if (assetUid) {
    window.location.hash = ROUTES.FORM_TABLE.replace(':uid', assetUid)
  }
  return Story()
}

// DRY loader to load the asset for the current story
const loadAssetForStory = async ({ args }: { args: any }) => {
  const assetUid = args?.asset?.uid
  if (assetUid) {
    actions.resources.loadAsset({ id: assetUid })
  }
  return {}
}

const getRouterParams = (assetUid: string) =>
  reactRouterParameters({
    location: {
      // We need route with uid, because `tableStore` uses `getRouteAssetUid`
      pathParams: { uid: assetUid },
    },
    routing: { path: ROUTES.FORM_TABLE },
  })

let savedTableSettings: UserAssetSettingsSettings = {}

/** Serves back what the story saved last, as the table refetches settings after each save. */
const tableSettingsMocks = [
  getMeAssetSettingsRetrieveMockHandler(() => getMeAssetSettingsRetrieveResponseMock({ settings: savedTableSettings })),
  getMeAssetSettingsUpdateMockHandler(async ({ request }) => {
    const body = await request.json()
    savedTableSettings = body.settings
    return getMeAssetSettingsUpdateResponseMock(body)
  }),
]

// Minimal asset and submissions for simple stories

// Default story asset and submissions
const minimalAsset = getAssetsRetrieveResponseMock({
  uid: 'audio-asset-uid',
  name: 'Audio form',
  deployment__active: true,
  has_deployment: true,
  settings: {},
  map_styles: {},
  content: {
    schema: '1',
    survey: [
      {
        type: QuestionTypeName.audio,
        $kuid: 'snd1',
        label: ['Record a sound'],
        $xpath: 'Record_a_sound',
        required: false,
        $autoname: 'Record_a_sound',
      },
    ],
    settings: {},
    translated: ['label'],
    translations: [null],
  },
  effective_permissions: [{ codename: 'change_submissions' }],
}) as unknown as AssetResponse

const minimalSubmissions = [
  assetDataFactory(1, {
    Record_a_sound: 'test1.mp3',
    _attachments: [
      {
        download_url: './test1.mp3',
        mimetype: 'audio/x-m3a',
        filename: 'uu/attachments/test1.mp3',
        media_file_basename: 'test1.mp3',
        uid: 'tst1',
        is_deleted: false,
        question_xpath: 'Record_a_sound',
      },
    ],
  }),
  assetDataFactory(2, {
    Record_a_sound: 'test2.mp3',
    _attachments: [
      {
        download_url: './test2.mp3',
        mimetype: 'audio/x-m3a',
        filename: 'uu/attachments/test2.mp3',
        media_file_basename: 'test2.mp3',
        uid: 'tst2',
        is_deleted: false,
        question_xpath: 'Record_a_sound',
      },
    ],
  }),
]

// ProcessingColumn story asset and submissions (unique UID)
const processingAsset = getAssetsRetrieveResponseMock({
  uid: 'audio-asset-uid-processing',
  name: 'Audio form with processing',
  deployment__active: true,
  has_deployment: true,
  settings: {},
  map_styles: {},
  content: {
    schema: '1',
    survey: [
      {
        type: QuestionTypeName.audio,
        $kuid: 'snd1',
        label: ['Record a sound'],
        $xpath: 'Record_a_sound',
        required: false,
        $autoname: 'Record_a_sound',
      },
    ],
    settings: {},
    translated: ['label'],
    translations: [null],
  },
  analysis_form_json: {
    additional_fields: [
      {
        name: 'transcript_en',
        type: 'transcript',
        source: 'Record_a_sound',
        dtpath: 'Record_a_sound/transcript_en',
        language: 'en',
      },
      {
        name: 'translation_fr',
        type: 'translation',
        source: 'Record_a_sound',
        dtpath: 'Record_a_sound/translation_fr',
        language: 'fr',
      },
      {
        name: 'translation_es',
        type: 'translation',
        source: 'Record_a_sound',
        dtpath: 'Record_a_sound/translation_es',
        language: 'es',
      },
    ],
  },
  effective_permissions: [{ codename: 'change_submissions' }],
}) as unknown as AssetResponse

const processingSubmissions = [
  assetDataFactory(1, {
    Record_a_sound: 'test1.mp3',
    _attachments: [
      {
        download_url: './test1.mp3',
        mimetype: 'audio/x-m3a',
        filename: 'uu/attachments/test1.mp3',
        media_file_basename: 'test1.mp3',
        uid: 'tst1',
        is_deleted: false,
        question_xpath: 'Record_a_sound',
      },
    ],
    _supplementalDetails: {
      Record_a_sound: {
        // Unaccepted automatic transcript (English) - shows Review button
        transcript: {
          languageCode: 'en',
          pendingReview: true,
          regionCode: null,
        },
        // Automatic translations (French accepted, Spanish pending)
        translation: {
          fr: {
            languageCode: 'fr',
            value: 'Ceci est une traduction automatique acceptée.',
          },
          es: {
            languageCode: 'es',
            pendingReview: true,
          },
        },
      },
    },
  }),
  assetDataFactory(2, {
    Record_a_sound: 'test2.mp3',
    _attachments: [
      {
        download_url: './test2.mp3',
        mimetype: 'audio/x-m3a',
        filename: 'uu/attachments/test2.mp3',
        media_file_basename: 'test2.mp3',
        uid: 'tst2',
        is_deleted: false,
        question_xpath: 'Record_a_sound',
      },
    ],
  }),
  assetDataFactory(3, {
    Record_a_sound: 'test3.mp3',
    _attachments: [
      {
        download_url: './test3.mp3',
        mimetype: 'audio/x-m3a',
        filename: 'uu/attachments/test3.mp3',
        media_file_basename: 'test3.mp3',
        uid: 'tst3',
        is_deleted: false,
        question_xpath: 'Record_a_sound',
      },
    ],
  }),
]
const processingBulkAction = getAssetsAdvancedFeaturesBulkActionsRetrieveResponseMock({
  status: BulkActionResponseStatusEnum.complete,
  action_id: ActionIdEnum.automatic_google_translation,
  question_xpath: 'Record_a_sound',
  submission_uuids: [processingSubmissions[1]['meta/rootUuid']],
  submission_statuses: [
    {
      uuid: processingSubmissions[1]['meta/rootUuid'],
      status: BulkActionSubmissionStatusResponseStatusEnum.complete,
      error: null,
    },
  ],
  params: { language: 'fr' },
  created_by: {
    username: 'zefir',
  },
})
const processingBulkAction2 = getAssetsAdvancedFeaturesBulkActionsRetrieveResponseMock({
  status: BulkActionResponseStatusEnum.in_progress,
  action_id: ActionIdEnum.automatic_google_translation,
  question_xpath: 'Record_a_sound',
  submission_uuids: [processingSubmissions[2]['meta/rootUuid']],
  submission_statuses: [
    {
      uuid: processingSubmissions[2]['meta/rootUuid'],
      status: BulkActionSubmissionStatusResponseStatusEnum.in_progress,
      error: null,
    },
  ],
  params: { language: 'es' },
  created_by: {
    username: 'other-user',
  },
})

const meta: Meta<typeof DataTableWrapper> = {
  title: 'Components/DataTableWrapper',
  component: DataTableWrapper,
  // Docs view does NOT work reliably for these stories due to per-story MSW handler and asset/submission isolation
  // issues.
  tags: ['!autodocs'],
  args: {
    asset: minimalAsset,
  },
  parameters: {
    a11y: { disable: true },
    reactRouter: getRouterParams(minimalAsset.uid),
    msw: {
      handlers: [
        meMock,
        getAssetsRetrieveMockHandler(minimalAsset),
        assetDataMock(minimalAsset.uid, minimalSubmissions),
        organizationMock(),
        organizationServiceUsageMock(),
        subscriptionMock(),
        bulkActionsMock(minimalAsset.uid, { results: [] }),
        ...tableSettingsMocks,
      ],
    },
  },
  decorators: [withRouter, queryClientDecorator, fixedHeightDecorator, setAssetHashDecorator],
  beforeEach: () => {
    savedTableSettings = {}
  },
  // No global loaders - use per-story loader for asset isolation. With global loader stories stop working and I already
  // spent too much time debugging this.
}

export default meta
type Story = StoryObj<typeof DataTableWrapper>

export const Default: Story = {
  args: {
    asset: minimalAsset,
  },
  parameters: {
    a11y: { disable: true },
    reactRouter: getRouterParams(minimalAsset.uid),
    msw: {
      handlers: [
        meMock,
        getAssetsRetrieveMockHandler(minimalAsset),
        assetDataMock(minimalAsset.uid, minimalSubmissions),
        organizationMock(),
        organizationServiceUsageMock(),
        subscriptionMock(),
        bulkActionsMock(minimalAsset.uid, { results: [] }),
        ...tableSettingsMocks,
      ],
    },
  },
  loaders: [loadAssetForStory],
}

/** Records the params of each submissions request, then falls through to `assetDataMock`. */
const onSubmissionsRequest = fn()
const submissionsRequestSpy = http.get(endpoints.ASSET_DATA_URL, ({ request }) => {
  onSubmissionsRequest(Object.fromEntries(new URL(request.url).searchParams))
})

/** Rebuilding the columns replaces the header cells, so we need to query again each time it happens */
function getHeaderCell(canvasElement: HTMLElement, columnLabel: string, className = 'rt-th') {
  const label = within(canvasElement).getByText(columnLabel, { selector: '.rt-thead.-header *' })
  const headerCell = label.closest<HTMLElement>('.rt-th')
  expect(headerCell).toHaveClass(className)
  return headerCell!
}

/** The table rebuilds its columns while it fetches, so we only touch the headers once it has finished loading. */
async function waitForTableLoaded(canvasElement: HTMLElement) {
  await waitFor(() => {
    expect(canvasElement.querySelector('.form-view__group--table-loaded')).toBeInTheDocument()
  })
}

/** A column rebuild remounts the header cells and closes an open menu, so we reopen it until the item shows. */
async function clickColumnMenuItem(canvasElement: HTMLElement, columnLabel: string, itemName: string) {
  await waitForTableLoaded(canvasElement)
  await waitFor(async () => {
    const trigger = getHeaderCell(canvasElement, columnLabel).querySelector<HTMLElement>(
      '.table-column-sort-dropdown-trigger-button',
    )!
    if (trigger.getAttribute('aria-expanded') !== 'true') {
      await userEvent.click(trigger)
    }
    // The menu is in a portal, outside the canvas. A synchronous find and click leaves no gap for a rebuild.
    within(document.body).getByRole('menuitem', { name: itemName }).click()
  })
}

/** Sorting fetches sorted submissions, while freezing only rebuilds the columns. */
export const SettingsChanges: Story = {
  ...Default,
  parameters: {
    ...Default.parameters,
    msw: { handlers: [submissionsRequestSpy, ...Default.parameters!.msw.handlers] },
  },
  beforeEach: () => {
    onSubmissionsRequest.mockClear()
  },
  play: async ({ canvasElement }) => {
    const column = 'Record a sound'
    // The previous story's table may still send a request, so we don't count the ones before the freeze.
    await clickColumnMenuItem(canvasElement, column, 'Sort A→Z')
    await waitFor(() => getHeaderCell(canvasElement, column, 'is-sorted'))
    expect(onSubmissionsRequest).toHaveBeenCalledWith(
      expect.objectContaining({ sort: expect.stringContaining('"Record_a_sound":1') }),
    )

    onSubmissionsRequest.mockClear()
    await clickColumnMenuItem(canvasElement, column, 'Freeze field')
    await waitFor(() => getHeaderCell(canvasElement, column, 'is-frozen'))
    expect(onSubmissionsRequest).not.toHaveBeenCalled()
  },
}

/** Symbols in a search reach the API as typed, URL and regex ones alike. */
export const SearchWithSymbols: Story = {
  ...SettingsChanges,
  play: async ({ canvasElement }) => {
    const [versionSearch] = await within(canvasElement).findAllByPlaceholderText('Search')
    await userEvent.type(versionSearch, '#&*')

    await waitFor(() =>
      expect(JSON.parse(onSubmissionsRequest.mock.lastCall?.[0].query)).toEqual({
        __version__: { $regex: '#&\\*', $options: 'i' },
      }),
    )
  },
}

/** Hiding a column keeps the other ones visible. */
export const HideColumn: Story = {
  ...Default,
  play: async ({ canvasElement }) => {
    await clickColumnMenuItem(canvasElement, 'Record a sound', 'Hide field')
    await waitFor(() => expect(within(canvasElement).queryByText('Record a sound')).not.toBeInTheDocument())
    expect(getHeaderCell(canvasElement, 'Validation')).toBeInTheDocument()
  },
}

/** Settings fail to load, so an error shows instead of the table. */
export const TableSettingsLoadError: Story = {
  ...Default,
  parameters: {
    ...Default.parameters,
    msw: {
      handlers: [
        http.get(
          `*${getMeAssetSettingsRetrieveUrl(minimalAsset.uid, DATA_TABLE_DISPLAY_TYPE)}`,
          () => new HttpResponse('Server Error (500)', { status: 500 }),
        ),
        ...Default.parameters!.msw.handlers,
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('Error: could not load data.')
    expect(canvas.queryByText('Record a sound')).not.toBeInTheDocument()
  },
}

/** Serves the default rows with a capped count. */
const withCount = (count: 'many' | 'unknown', next: string | null): Story => ({
  ...Default,
  parameters: {
    ...Default.parameters,
    msw: {
      handlers: [
        assetDataMock(minimalAsset.uid, minimalSubmissions, { count, next }),
        ...Default.parameters!.msw.handlers,
      ],
    },
  },
  beforeEach: seedEnvStore({ limited_count_max_rows: 1000 }),
})

/** Past the limit, the footer drops the page total and paging goes on. */
export const ManyCount: Story = {
  ...withCount('many', 'http://kf.kobo.local/next-page/'),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('1000+ results')
    expect(canvasElement.querySelector('.-totalPages')).not.toBeInTheDocument()
    expect(canvas.getByRole('button', { name: 'Next' })).toBeEnabled()
  },
}

/** A timed out count, on the last page. */
export const UnknownCount: Story = {
  ...withCount('unknown', null),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await canvas.findByText('unknown results')
    expect(canvasElement.querySelector('.-totalPages')).not.toBeInTheDocument()
    expect(canvas.getByRole('button', { name: 'Next' })).toBeDisabled()
  },
}

export const ProcessingColumnAndBanner: Story = {
  args: {
    asset: processingAsset,
  },
  parameters: {
    a11y: { disable: true },
    reactRouter: getRouterParams(processingAsset.uid),
    msw: {
      handlers: [
        meMock,
        getAssetsRetrieveMockHandler(processingAsset),
        assetDataMock(processingAsset.uid, processingSubmissions),
        organizationMock(),
        organizationServiceUsageMock(),
        subscriptionMock(),
        bulkActionsMock(processingAsset.uid, { results: [processingBulkAction, processingBulkAction2] }),
        ...tableSettingsMocks,
      ],
    },
  },
  decorators: [withBulkProcessingBannerSessionReset],
  loaders: [loadAssetForStory],
}

export const ProcessingAndLimitsBannersTogether: Story = {
  args: {
    asset: processingAsset,
  },
  parameters: {
    a11y: { disable: true },
    reactRouter: getRouterParams(processingAsset.uid),
    msw: {
      handlers: [
        meMock,
        getAssetsRetrieveMockHandler(processingAsset),
        assetDataMock(processingAsset.uid, processingSubmissions),
        organizationMock(),
        // Shows both BulkProcessingBanner (active jobs) + OverLimitBanner (exceeded submission limit)
        organizationServiceUsageMock(undefined, organizationServiceUsageFactory.submissionExceeded()),
        subscriptionMock(),
        bulkActionsMock(processingAsset.uid, { results: [processingBulkAction, processingBulkAction2] }),
        ...tableSettingsMocks,
      ],
    },
  },
  decorators: [initializeSubscriptionStoreDecorator, withBulkProcessingBannerSessionReset],
  loaders: [loadAssetForStory],
}

// Stories for testing LimitNotifications banner
export const StorageLimitWarningBanner: Story = {
  args: {
    asset: minimalAsset,
  },
  parameters: {
    a11y: { disable: true },
    reactRouter: getRouterParams(minimalAsset.uid),
    msw: {
      handlers: [
        meMock,
        getAssetsRetrieveMockHandler(minimalAsset),
        assetDataMock(minimalAsset.uid, minimalSubmissions),
        organizationMock(),
        organizationServiceUsageMock(undefined, organizationServiceUsageFactory.storageWarning()),
        bulkActionsMock(minimalAsset.uid, { results: [] }),
        ...tableSettingsMocks,
      ],
    },
  },
  decorators: [initializeSubscriptionStoreDecorator],
  loaders: [loadAssetForStory],
}

export const StorageExceededBanner: Story = {
  args: {
    asset: minimalAsset,
  },
  parameters: {
    a11y: { disable: true },
    reactRouter: getRouterParams(minimalAsset.uid),
    msw: {
      handlers: [
        meMock,
        getAssetsRetrieveMockHandler(minimalAsset),
        assetDataMock(minimalAsset.uid, minimalSubmissions),
        organizationMock(),
        organizationServiceUsageMock(undefined, organizationServiceUsageFactory.storageExceeded()),
        bulkActionsMock(minimalAsset.uid, { results: [] }),
        ...tableSettingsMocks,
      ],
    },
  },
  decorators: [initializeSubscriptionStoreDecorator],
  loaders: [loadAssetForStory],
}

export const SubmissionExceededBanner: Story = {
  args: {
    asset: minimalAsset,
  },
  parameters: {
    a11y: { disable: true },
    reactRouter: getRouterParams(minimalAsset.uid),
    msw: {
      handlers: [
        meMock,
        getAssetsRetrieveMockHandler(minimalAsset),
        assetDataMock(minimalAsset.uid, minimalSubmissions),
        organizationMock(),
        organizationServiceUsageMock(undefined, organizationServiceUsageFactory.submissionExceeded()),
        bulkActionsMock(minimalAsset.uid, { results: [] }),
        ...tableSettingsMocks,
      ],
    },
  },
  decorators: [initializeSubscriptionStoreDecorator],
  loaders: [loadAssetForStory],
}

export const StorageAndSubmissionExceededBanner: Story = {
  args: {
    asset: minimalAsset,
  },
  parameters: {
    a11y: { disable: true },
    reactRouter: getRouterParams(minimalAsset.uid),
    msw: {
      handlers: [
        meMock,
        getAssetsRetrieveMockHandler(minimalAsset),
        assetDataMock(minimalAsset.uid, minimalSubmissions),
        organizationMock(),
        organizationServiceUsageMock(undefined, organizationServiceUsageFactory.bothExceeded()),
        bulkActionsMock(minimalAsset.uid, { results: [] }),
        ...tableSettingsMocks,
      ],
    },
  },
  decorators: [initializeSubscriptionStoreDecorator],
  loaders: [loadAssetForStory],
}
