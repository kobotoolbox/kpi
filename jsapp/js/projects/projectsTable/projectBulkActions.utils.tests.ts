import * as chai from 'chai'
import type { AssetResponse } from '#/dataInterface'
import { getBulkArchiveState } from './projectBulkActions.utils'

const makeAssets = (...statuses: Array<AssetResponse['deployment_status']>) =>
  statuses.map((deployment_status) => ({ deployment_status }) as AssetResponse)

describe('getBulkArchiveState', () => {
  it('offers archive when every asset is deployed', () => {
    chai.expect(getBulkArchiveState(makeAssets('deployed', 'deployed'))).to.deep.equal({
      action: 'archive',
      tooltip: 'Archive',
    })
  })

  it('offers unarchive when every asset is archived', () => {
    chai.expect(getBulkArchiveState(makeAssets('archived', 'archived'))).to.deep.equal({
      action: 'unarchive',
      tooltip: 'Unarchive',
    })
  })

  it('offers no action for a single draft', () => {
    chai.expect(getBulkArchiveState(makeAssets('draft', 'deployed'))).to.deep.equal({
      action: null,
      tooltip: 'Draft project selected',
    })
  })

  it('offers no action for several drafts', () => {
    chai.expect(getBulkArchiveState(makeAssets('draft', 'draft', 'archived'))).to.deep.equal({
      action: null,
      tooltip: 'Draft projects selected',
    })
  })

  it('offers no action for a mix of deployed and archived', () => {
    chai.expect(getBulkArchiveState(makeAssets('deployed', 'archived'))).to.deep.equal({
      action: null,
      tooltip: 'Multiple statuses selected',
    })
  })

  it('reports drafts ahead of the mixed-status message', () => {
    chai
      .expect(getBulkArchiveState(makeAssets('draft', 'deployed', 'archived')).tooltip)
      .to.equal('Draft project selected')
  })
})
