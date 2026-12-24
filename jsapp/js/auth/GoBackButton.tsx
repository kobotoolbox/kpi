import { Link } from 'react-router-dom'
import { useAuthRouteWithNext } from '#/auth/useNextRoute'
import ButtonNew from '#/components/common/ButtonNew'

export interface GoBackButtonProps {
  /** For a step inside one route. Without it the button links to the login screen, keeping `next`. */
  onClick?: () => void
  loading?: boolean
  /** `onClick` button only, as a link starts no logout to race */
  disabled?: boolean
}

/** The way out under a form's main button, for someone who changed their mind. */
export default function GoBackButton({ onClick, loading, disabled }: GoBackButtonProps) {
  // Signing in another way should still land on the page they came for
  const loginRoute = useAuthRouteWithNext()

  if (onClick) {
    // `type='button'` so it never submits the form it sits in
    return (
      <ButtonNew
        type='button'
        variant='transparent'
        size='lg'
        fullWidth
        onClick={onClick}
        loading={loading}
        disabled={disabled}
      >
        {t('Go back')}
      </ButtonNew>
    )
  }
  return (
    <ButtonNew component={Link} to={loginRoute} variant='transparent' size='lg' fullWidth>
      {t('Go back')}
    </ButtonNew>
  )
}
