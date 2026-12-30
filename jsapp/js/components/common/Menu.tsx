// eslint-disable-next-line no-restricted-imports -- This file is the Kobo wrapper for the component
import { Menu as MenuMantine } from '@mantine/core'
import type { MenuProps as MenuPropsMantine } from '@mantine/core'
import MenuItem from './MenuItem'

export type MenuProps = MenuPropsMantine

function Menu(props: MenuProps) {
  return <MenuMantine {...props} />
}

Menu.Item = MenuItem
Menu.Target = MenuMantine.Target
Menu.Dropdown = MenuMantine.Dropdown
Menu.Label = MenuMantine.Label
Menu.Divider = MenuMantine.Divider
Menu.Sub = MenuMantine.Sub

export default Menu
