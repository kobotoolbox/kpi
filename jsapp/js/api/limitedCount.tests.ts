import { formatCount, getPageCount, isExactCount } from './limitedCount'

describe('isExactCount', () => {
  it('is true for a number, zero included', () => {
    chai.expect(isExactCount(17)).to.equal(true)
    chai.expect(isExactCount(0)).to.equal(true)
  })

  it('is false for a capped, timed out or missing count', () => {
    chai.expect(isExactCount('many')).to.equal(false)
    chai.expect(isExactCount('unknown')).to.equal(false)
    chai.expect(isExactCount(undefined)).to.equal(false)
  })
})

describe('formatCount', () => {
  it('shows a number as it is', () => {
    chai.expect(formatCount(17, 4999)).to.equal('17')
    chai.expect(formatCount(0, 4999)).to.equal('0')
  })

  it("shows 'many' as the limit with a plus", () => {
    chai.expect(formatCount('many', 4999)).to.equal('4999+')
  })

  it("shows 'unknown' as unknown", () => {
    chai.expect(formatCount('unknown', 4999)).to.equal('unknown')
  })
})

describe('getPageCount', () => {
  it('rounds a partial page up', () => {
    chai.expect(getPageCount(101, 100)).to.equal(2)
    chai.expect(getPageCount(100, 100)).to.equal(1)
    chai.expect(getPageCount(0, 100)).to.equal(0)
  })

  it('has no page count for a capped, timed out or missing count', () => {
    chai.expect(getPageCount('many', 100)).to.equal(undefined)
    chai.expect(getPageCount('unknown', 100)).to.equal(undefined)
    chai.expect(getPageCount(undefined, 100)).to.equal(undefined)
  })
})
