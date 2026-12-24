import { QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { createElement } from 'react'
import { ServerError } from '#/api/ServerError'
import type { UserAssetSettingsSettings } from '#/api/models/userAssetSettingsSettings'
import { applyUserTeamOrganizationMutationDefaults } from '#/api/mutation-defaults/user-team-organization-usage'
import { fetchWithAuth } from '#/api/orval.mutator'
import { queryClient } from '#/api/queryClient'
import {
  getMeAssetSettingsRetrieveQueryKey,
  getMeAssetSettingsUpdateUrl,
} from '#/api/react-query/user-team-organization-usage'
import { getMeAssetSettingsRetrieveResponseMock } from '#/api/react-query/user-team-organization-usage/msw'
import { DATA_TABLE_SETTINGS, SortValues } from '#/components/submissions/tableConstants'
import {
  getFrozenColumns,
  getShowGroupName,
  getSortBy,
  isFieldFrozen,
  isFieldVisible,
} from '#/components/submissions/tableSettingsUtils'
import tableStore, { DATA_TABLE_DISPLAY_TYPE, useTableSettingsQuery } from '#/components/submissions/tableStore'
import { getRouteAssetUid } from '#/router/routerUtils'

jest.mock('#/router/routerUtils', () => ({
  ...jest.requireActual('#/router/routerUtils'),
  getRouteAssetUid: jest.fn(),
}))
jest.mock('#/api/orval.mutator', () => ({ fetchWithAuth: jest.fn() }))
// Both stores send a request on import. It fails in jsdom soon after and breaks the suite if a test is still running.
jest.mock('#/envStore', () => ({ __esModule: true, default: { data: {} } }))
jest.mock('#/stores/profile', () => ({ __esModule: true, default: {} }))

const mockGetRouteAssetUid = getRouteAssetUid as jest.Mock
const mockFetchWithAuth = fetchWithAuth as jest.Mock

const settingsResponse = (settings: UserAssetSettingsSettings) => ({
  status: 200,
  headers: new Headers(),
  data: getMeAssetSettingsRetrieveResponseMock({ settings }),
})

const serverError = () => ServerError.new(new Response('Server Error (500)', { status: 500 }))

let serverSettings: UserAssetSettingsSettings

/** Keeps the settings of the last save and returns them, like the endpoint. */
const fakeEndpoint = async (_url: string, config: RequestInit) => {
  if (config.method === 'PUT') serverSettings = JSON.parse(config.body as string).settings
  return settingsResponse(serverSettings)
}

/** Keeps the next request waiting until the test lets it through or fails it. */
function holdNextRequest() {
  let release = (_isFailing: boolean) => {}
  mockFetchWithAuth.mockImplementationOnce(
    (url, config) =>
      new Promise((resolve, reject) => {
        release = (isFailing) => (isFailing ? serverError().then(reject) : resolve(fakeEndpoint(url, config)))
      }),
  )
  return { finish: () => release(false), fail: () => release(true) }
}

function seedSettings(settings: UserAssetSettingsSettings, assetUid = 'assetA') {
  queryClient.setQueryData(
    getMeAssetSettingsRetrieveQueryKey(assetUid, DATA_TABLE_DISPLAY_TYPE),
    settingsResponse(settings),
  )
}

const renderTableSettingsQuery = () =>
  renderHook(() => useTableSettingsQuery('assetA'), {
    wrapper: ({ children }) => createElement(QueryClientProvider, { client: queryClient }, children),
  })

/** Optimistic updates and requests land after a few promises. */
const settle = () => new Promise((resolve) => setTimeout(resolve))

const getSettings = () => tableStore.getTableSettings()

const countRequests = (method: 'GET' | 'PUT') =>
  mockFetchWithAuth.mock.calls.filter(([, config]) => config.method === method).length

/** Settings in the PUT bodies, in the order they went out. */
const getSavedSettings = () =>
  mockFetchWithAuth.mock.calls
    .filter(([, config]) => config.method === 'PUT')
    .map(([url, config]) => [url, JSON.parse(config.body).settings])

// Tests use the app's client, as the global rollback and refetch callbacks only act on it.
applyUserTeamOrganizationMutationDefaults(queryClient)

describe('tableStore', () => {
  beforeEach(() => {
    mockGetRouteAssetUid.mockReturnValue('assetA')
    mockFetchWithAuth.mockReset().mockImplementation(fakeEndpoint)
    serverSettings = {}
    queryClient.clear()
    seedSettings({})
  })

  it('should save settings of the route asset', async () => {
    seedSettings({ [DATA_TABLE_SETTINGS.SHOW_HXL]: true }, 'assetB')

    tableStore.setSortBy('Name', SortValues.ASCENDING)
    mockGetRouteAssetUid.mockReturnValue('assetB')
    tableStore.setFrozenColumn('Age', true)
    await settle()

    chai.expect(getSavedSettings()).to.deep.equal([
      [
        getMeAssetSettingsUpdateUrl('assetA', DATA_TABLE_DISPLAY_TYPE),
        { [DATA_TABLE_SETTINGS.SORT_BY]: { fieldId: 'Name', value: SortValues.ASCENDING } },
      ],
      [
        getMeAssetSettingsUpdateUrl('assetB', DATA_TABLE_DISPLAY_TYPE),
        { [DATA_TABLE_SETTINGS.SHOW_HXL]: true, [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: ['Age'] },
      ],
    ])
    chai.expect(getSortBy(getSettings())).to.equal(null)
  })

  it('should drop settings set to `null`', async () => {
    tableStore.setFrozenColumn('Age', true)
    await settle()
    tableStore.setFrozenColumn('Age', false)
    await settle()

    chai.expect(getSavedSettings().at(-1)?.[1]).to.deep.equal({})
    chai.expect(getFrozenColumns(getSettings())).to.deep.equal([])
  })

  it('should show the change before the save is done', async () => {
    holdNextRequest()

    tableStore.setFrozenColumn('Age', true)
    await settle()

    chai.expect(isFieldFrozen(getSettings(), 'Age')).to.equal(true)
  })

  it('should send one save at a time', async () => {
    const firstSave = holdNextRequest()

    tableStore.setFrozenColumn('Name', true)
    await settle()
    tableStore.setFrozenColumn('Age', true)
    await settle()
    chai.expect(getSavedSettings()).to.have.length(1)

    firstSave.finish()
    await settle()
    chai
      .expect(getSavedSettings().map(([, settings]) => settings))
      .to.deep.equal([
        { [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: ['Name'] },
        { [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: ['Name', 'Age'] },
      ])
  })

  it('should roll back a failed save', async () => {
    mockFetchWithAuth.mockRejectedValueOnce(await serverError())

    tableStore.setFrozenColumn('Age', true)
    await waitFor(() => chai.expect(queryClient.isMutating()).to.equal(0))

    chai.expect(isFieldFrozen(getSettings(), 'Age')).to.equal(false)
  })

  it('should keep the queued settings when an earlier save fails', async () => {
    const firstSave = holdNextRequest()

    tableStore.setFrozenColumn('Name', true)
    await settle()
    tableStore.setFrozenColumn('Age', true)
    await settle()
    firstSave.fail()
    await waitFor(() => chai.expect(queryClient.isMutating()).to.equal(0))

    // The queued save sent both columns.
    chai.expect(serverSettings).to.deep.equal({ [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: ['Name', 'Age'] })
    chai.expect(getSettings()).to.deep.equal(serverSettings)
  })

  it('should not refetch settings while a save is running', async () => {
    const firstSave = holdNextRequest()

    tableStore.setFrozenColumn('Name', true)
    await settle()
    // Like opening Table Settings, which mounts another `useTableSettingsQuery`.
    const { result } = renderTableSettingsQuery()
    await settle()
    tableStore.setFrozenColumn('Age', true)
    firstSave.finish()
    await waitFor(() => chai.expect(queryClient.isMutating()).to.equal(0))

    chai.expect(serverSettings).to.deep.equal({ [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: ['Name', 'Age'] })
    await waitFor(() => chai.expect(result.current.data).to.deep.equal(serverSettings))
  })

  it('should refetch settings once the last queued save is done', async () => {
    const { result } = renderTableSettingsQuery()
    await waitFor(() => chai.expect(queryClient.isFetching()).to.equal(0))
    const firstSave = holdNextRequest()
    const secondSave = holdNextRequest()

    tableStore.setFrozenColumn('Name', true)
    await settle()
    tableStore.setFrozenColumn('Age', true)
    await settle()
    firstSave.finish()
    await waitFor(() => chai.expect(countRequests('PUT')).to.equal(2))
    chai.expect(countRequests('GET')).to.equal(1)

    secondSave.finish()
    await waitFor(() => chai.expect(countRequests('GET')).to.equal(2))
    await waitFor(() => chai.expect(result.current.data).to.deep.equal(serverSettings))
  })

  it('should roll back a failed save while another asset saves', async () => {
    const firstSave = holdNextRequest()
    holdNextRequest()

    tableStore.setFrozenColumn('Age', true)
    await settle()
    mockGetRouteAssetUid.mockReturnValue('assetB')
    tableStore.setFrozenColumn('Name', true)
    await settle()
    firstSave.fail()
    await waitFor(() => chai.expect(countRequests('PUT')).to.equal(2))

    mockGetRouteAssetUid.mockReturnValue('assetA')
    chai.expect(isFieldFrozen(getSettings(), 'Age')).to.equal(false)
  })

  it('should refetch settings while another asset saves', async () => {
    holdNextRequest()
    mockGetRouteAssetUid.mockReturnValue('assetB')
    tableStore.setFrozenColumn('Name', true)
    await settle()

    renderTableSettingsQuery()

    await waitFor(() => chai.expect(countRequests('GET')).to.equal(1))
  })

  it('should start with defaults until settings load', () => {
    queryClient.clear()

    chai.expect(getSettings()).to.deep.equal({})
    chai.expect(getShowGroupName(getSettings())).to.equal(true)
  })

  it('should freeze and unfreeze columns without touching the other ones', async () => {
    for (const [fieldId, isFrozen] of [
      ['Name', true],
      ['Age', true],
      ['City', true],
      ['Age', false],
    ] as const) {
      tableStore.setFrozenColumn(fieldId, isFrozen)
      await settle()
    }

    chai.expect(getFrozenColumns(getSettings())).to.deep.equal(['Name', 'City'])
    chai.expect(isFieldFrozen(getSettings(), 'Age')).to.equal(false)
    chai.expect(isFieldFrozen(getSettings(), 'City')).to.equal(true)
  })

  it('should read a single frozen column from old settings', async () => {
    seedSettings({ [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: 'Age' })

    tableStore.setFrozenColumn('Name', true)
    await settle()

    chai.expect(getFrozenColumns(getSettings())).to.deep.equal(['Age', 'Name'])
  })

  it('should unfreeze only the columns being hidden', async () => {
    seedSettings({ [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: ['First_name', 'start'] })

    tableStore.hideField('start')
    await settle()

    chai.expect(tableStore.getHiddenColumns()).to.deep.equal(['start'])
    chai.expect(getFrozenColumns(getSettings())).to.deep.equal(['First_name'])
  })

  it('should show columns added to the form after some were hidden', async () => {
    tableStore.hideField('start')
    await settle()

    chai.expect(isFieldVisible(getSettings(), 'start')).to.equal(false)
    chai.expect(isFieldVisible(getSettings(), 'New_question')).to.equal(true)
  })

  it('should not let callers mutate stored hidden columns', () => {
    seedSettings({ [DATA_TABLE_SETTINGS.HIDDEN_COLUMNS]: ['start'] })

    tableStore.getHiddenColumns().push('Name')

    chai.expect(isFieldVisible(getSettings(), 'Name')).to.equal(true)
  })

  it('should unsort when hiding the sorted column', async () => {
    seedSettings({ [DATA_TABLE_SETTINGS.SORT_BY]: { fieldId: 'Age', value: SortValues.ASCENDING } })

    tableStore.setHiddenColumns(['Name', 'Age'])
    await settle()

    chai.expect(getSortBy(getSettings())).to.equal(null)
  })

  it('should drop hidden columns when showing all', async () => {
    seedSettings({ [DATA_TABLE_SETTINGS.HIDDEN_COLUMNS]: ['Age'] })

    tableStore.showAllFields()
    await settle()

    chai.expect(getSavedSettings().at(-1)?.[1]).to.deep.equal({})
  })

  it('should not save anything outside of an asset route', async () => {
    mockGetRouteAssetUid.mockReturnValue(null)
    const consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {})

    tableStore.setSortBy('Name', SortValues.ASCENDING)
    await settle()

    chai.expect(mockFetchWithAuth.mock.calls).to.have.length(0)
    consoleErrorSpy.mockRestore()
  })

  it('should re-render `useTableSettingsQuery` on change', async () => {
    queryClient.clear()
    const { result } = renderTableSettingsQuery()
    await waitFor(() => chai.expect(result.current.data).to.deep.equal({}))

    tableStore.setFrozenColumn('Age', true)

    // react-query tells React on a timer, so a fixed `settle` can miss it.
    await waitFor(() =>
      chai.expect(result.current.data).to.deep.equal({ [DATA_TABLE_SETTINGS.FROZEN_COLUMN]: ['Age'] }),
    )
  })

  it('should not retry settings the server failed to load', async () => {
    queryClient.clear()
    mockFetchWithAuth.mockRejectedValueOnce(await serverError())

    const { result } = renderTableSettingsQuery()

    await waitFor(() => chai.expect(result.current.isLoadingError).to.equal(true))
    chai.expect(mockFetchWithAuth.mock.calls).to.have.length(1)
  })
})
