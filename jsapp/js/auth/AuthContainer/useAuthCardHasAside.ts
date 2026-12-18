import { createContext, useContext } from 'react'

/** Set by `AuthCard` */
export const AuthCardHasAsideContext = createContext(false)

/** Whether the card around this has a side column. `false` outside a card. */
export function useAuthCardHasAside(): boolean {
  return useContext(AuthCardHasAsideContext)
}
