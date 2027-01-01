var mockedDialog: {
  elements: { buttons: { primary: { children: { setAttribute: jest.Mock; innerText: string }[] } } }
  set: jest.Mock
  show: jest.Mock
  destroy: jest.Mock
}
jest.mock('alertifyjs', () => {
  mockedDialog = {
    elements: {
      buttons: {
        primary: {
          children: [
            { setAttribute: jest.fn(), innerText: '' },
            { setAttribute: jest.fn(), innerText: '' },
          ],
        },
      },
    },
    set: jest.fn().mockReturnThis(),
    show: jest.fn().mockReturnThis(),
    destroy: jest.fn(),
  }
  return {
    __esModule: true,
    default: { dialog: jest.fn(() => mockedDialog) },
  }
})
jest.mock('#/stores/profile', () => ({ __esModule: true, default: { currentAccount: { username: 'testuser' } } }))
jest.mock('./actions', () => ({ actions: { resources: { cloneAsset: jest.fn() } } }))
jest.mock('./assetUtils', () => ({ __esModule: true, default: { getAssetDisplayName: jest.fn() } }))
jest.mock('./components/AssetTagsModal', () => ({ openAssetTagsModal: jest.fn() }))
jest.mock('./components/library/myLibraryStore', () => ({ __esModule: true, default: {} }))
jest.mock('./components/modalForms/openLibraryAssetModal', () => ({ openLibraryAssetModal: jest.fn() }))
jest.mock('./components/permissions/openSharingModal', () => ({ openSharingModal: jest.fn() }))
jest.mock('./components/permissions/utils', () => ({ userCan: jest.fn() }))
jest.mock('./project/FormLanguagesManager', () => ({ openFormLanguagesModal: jest.fn() }))
jest.mock('./router/legacy', () => ({ router: { navigate: jest.fn() } }))
jest.mock('./router/routerUtils', () => ({ isAnyLibraryRoute: jest.fn(() => false) }))
jest.mock('./utils', () => ({ notify: Object.assign(jest.fn(), { error: jest.fn() }) }))

import * as chai from 'chai'
import { cloneAssetAsTemplate } from './assetQuickActions'

describe('cloneAssetAsTemplate', () => {
  beforeEach(() => {
    jest.clearAllMocks()
  })

  it('passes special characters unescaped as the prompt default value', () => {
    const sourceName = `don't breathe "this" & <that>`
    cloneAssetAsTemplate('uid123', sourceName)

    chai.expect(mockedDialog.set.mock.calls).to.have.lengthOf(1)
    chai.expect(mockedDialog.set.mock.calls[0][0].value).to.equal(sourceName)
    chai.expect(mockedDialog.show.mock.calls).to.have.lengthOf(1)
  })
})
