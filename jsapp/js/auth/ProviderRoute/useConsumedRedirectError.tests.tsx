import { renderHook } from '@testing-library/react'
import React from 'react'
import { MemoryRouter } from 'react-router-dom'
import { useConsumedRedirectError } from './useConsumedRedirectError'

const renderInRouter = () =>
  renderHook(() => useConsumedRedirectError(), {
    wrapper: ({ children }) => <MemoryRouter>{children}</MemoryRouter>,
  })

describe('useConsumedRedirectError', () => {
  afterEach(() => {
    window.history.replaceState(null, '', '/')
  })

  it('returns the code and clears it, with what allauth writes alongside, from the address bar', () => {
    // Where allauth puts it on a hash route app: before the `#`, so hash navigation keeps it
    window.history.replaceState(null, '', '/?error=email_taken&error_process=login&keep=1#/auth/provider/signup')

    const { result } = renderInRouter()

    chai.expect(result.current).to.equal('email_taken')
    chai.expect(window.location.search).to.equal('?keep=1')
    chai.expect(window.location.hash).to.equal('#/auth/provider/signup')
  })

  it('leaves the address bar alone when there is no error', () => {
    window.history.replaceState(null, '', '/?keep=1#/auth/provider/signup')

    const { result } = renderInRouter()

    chai.expect(result.current).to.equal(null)
    chai.expect(window.location.search).to.equal('?keep=1')
  })
})
