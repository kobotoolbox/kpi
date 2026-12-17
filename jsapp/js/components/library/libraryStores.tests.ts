import type { LimitedCount } from '#/api/limitedCount'
import type { AssetResponse, AssetsResponse } from '#/dataInterface'
import myLibraryStore from './myLibraryStore'
import publicCollectionsStore from './publicCollectionsStore'
import singleCollectionStore from './singleCollectionStore'

// The real stores request `/environment/` and `/me/` as soon as they load
jest.mock('#/envStore', () => {
  return { __esModule: true, default: { data: { limited_count_max_rows: 4999 } } }
})
jest.mock('#/stores/profile', () => {
  return { __esModule: true, default: { currentAccount: { username: 'testuser' } } }
})

const asset = { uid: 'aTestAsset', asset_type: 'question', parent: null } as unknown as AssetResponse

function buildResponse(count: LimitedCount, hasNext: boolean, results = [asset]): AssetsResponse {
  return { count, next: hasNext ? 'https://kf.example/next' : null, previous: null, results }
}

describe.each([
  ['myLibraryStore', myLibraryStore],
  ['singleCollectionStore', singleCollectionStore],
  ['publicCollectionsStore', publicCollectionsStore],
])('%s', (_name, store) => {
  let fetchData: jest.SpyInstance

  beforeEach(() => {
    // The stores are singletons, so every test starts from a known page
    store.data.currentPage = 0
    store.data.assets = []
    fetchData = jest.spyOn(store, 'fetchData').mockImplementation(() => {})
  })

  afterEach(() => {
    jest.restoreAllMocks()
  })

  it('counts pages when the count is exact', () => {
    const count = store.PAGE_SIZE * 2 + 1
    store.onSearchCompleted(buildResponse(count, true))
    chai.expect(store.data.totalPages).to.equal(3)
    chai.expect(store.data.totalSearchAssets).to.equal(count)
  })

  it.each<[LimitedCount, boolean]>([
    ['many', true],
    ['many', false],
    ['unknown', true],
    ['unknown', false],
  ])('leaves the page count out for a %s count, with a next page: %s', (count, hasNext) => {
    store.onSearchCompleted(buildResponse(count, hasNext))
    chai.expect(store.data.totalPages ?? null).to.equal(null)
    chai.expect(store.data.hasNextPage).to.equal(hasNext)
    chai.expect(store.data.totalSearchAssets).to.equal(count)
  })

  it('goes back one page when a later page comes back empty', () => {
    store.data.currentPage = 2
    store.onSearchCompleted(buildResponse('many', false, []))
    chai.expect(store.data.currentPage).to.equal(1)
    chai.expect(fetchData.mock.calls).to.deep.equal([[true]])
  })

  it('keeps an empty first page', () => {
    store.onSearchCompleted(buildResponse(0, false, []))
    chai.expect(store.data.currentPage).to.equal(0)
    chai.expect(store.data.assets).to.deep.equal([])
    chai.expect(fetchData.mock.calls).to.deep.equal([])
  })
})

describe.each([
  ['myLibraryStore', myLibraryStore],
  ['singleCollectionStore', singleCollectionStore],
])('%s user total', (_name, store) => {
  beforeEach(() => {
    jest.spyOn(store, 'fetchData').mockImplementation(() => {})
  })

  afterEach(() => {
    jest.restoreAllMocks()
  })

  it('adds a created asset to an exact total', () => {
    store.data.totalUserAssets = 4
    store.onAssetCreated(asset)
    chai.expect(store.data.totalUserAssets).to.equal(5)
  })

  it.each<LimitedCount>(['many', 'unknown'])('leaves a %s total as it is', (count) => {
    store.data.totalUserAssets = count
    store.onAssetCreated(asset)
    chai.expect(store.data.totalUserAssets).to.equal(count)
  })
})
