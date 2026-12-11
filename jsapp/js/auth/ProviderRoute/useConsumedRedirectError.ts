import { useEffect, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { readProviderRedirectError } from './providerRedirect'

/**
 * The `?error=` a failed handshake came back with, read once and then cleared. `window.location.search` survives hash
 * navigation, so it would otherwise follow the user to every later screen.
 */
export function useConsumedRedirectError(): string | null {
  const { search } = useLocation()
  const [code] = useState(() => readProviderRedirectError(window.location.search, search))

  useEffect(() => {
    if (!code) {
      return
    }
    const url = new URL(window.location.href)
    url.searchParams.delete('error')
    // allauth writes this one alongside. Nothing reads it, and it would otherwise follow the user around.
    url.searchParams.delete('error_process')
    window.history.replaceState(window.history.state, '', url)
  }, [code])

  return code
}
