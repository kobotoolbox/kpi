import { getPagerState } from './getPagerState'

describe('getPagerState', () => {
  it('shows the page out of the total when the page count is exact', () => {
    chai.expect(getPagerState(2, 12)).to.deep.equal({ label: '3/12', isFirstPage: false, isLastPage: false })
  })

  it('disables Next on the last page when the page count is exact, whatever hasNextPage says', () => {
    chai.expect(getPagerState(11, 12, true)?.isLastPage).to.equal(true)
  })

  it('shows 1/1 instead of 1/0 for an empty list', () => {
    chai.expect(getPagerState(0, 0)).to.deep.equal({ label: '1/1', isFirstPage: true, isLastPage: true })
  })

  it('shows only the page without an exact page count', () => {
    chai.expect(getPagerState(2, undefined, true)).to.deep.equal({ label: '3', isFirstPage: false, isLastPage: false })
  })

  it('disables Next when there is no next page and no exact page count', () => {
    chai.expect(getPagerState(2, undefined, false)?.isLastPage).to.equal(true)
  })

  it('returns null until either the page count or the next page is known', () => {
    chai.expect(getPagerState(0)).to.equal(null)
  })
})
