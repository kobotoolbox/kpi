import { Title } from '@mantine/core'
import { useAuthCardHasAside } from './useAuthCardHasAside'

/** A screen's heading: left-aligned with aside, or centred otherwise */
export default function AuthTitle({ children }: { children: React.ReactNode }) {
  const hasAside = useAuthCardHasAside()

  return (
    <Title order={1} size='h3' ta={hasAside ? undefined : 'center'}>
      {children}
    </Title>
  )
}
