// eslint-disable-next-line no-restricted-imports -- This file is the Kobo wrapper for the component
import { PasswordInput as PasswordInputMantine } from '@mantine/core'
import type { PasswordInputProps as PasswordInputPropsMantine } from '@mantine/core'
import { IconEye, IconEyeOff } from '@tabler/icons-react'
import KoboIcon from './KoboIcon'

export type PasswordInputProps = PasswordInputPropsMantine

/** A matching eye pair, sized by the input like Mantine's own. `reveal` means the password is visible. */
function VisibilityToggleIcon({ reveal }: { reveal: boolean }) {
  return (
    <KoboIcon
      icon={reveal ? IconEyeOff : IconEye}
      style={{ width: 'var(--psi-icon-size)', height: 'var(--psi-icon-size)' }}
    />
  )
}

// `withProps` keeps ref forwarding and `.extend`, which a plain function wrapper drops
const PasswordInput = PasswordInputMantine.withProps({ visibilityToggleIcon: VisibilityToggleIcon })
export default PasswordInput
