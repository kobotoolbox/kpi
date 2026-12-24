import { type MenuItemProps, Tooltip } from '@mantine/core'
import Menu from '#/components/common/Menu'
import { KOBO_Z_INDEX } from '#/theme/kobo/zIndex'

interface MenuItemWithDisabledReasonProps extends Omit<MenuItemProps, 'disabled'> {
  /** Disables the item, showing this as its tooltip. */
  disabledReason?: string
  onClick?: () => void
}

/**
 * A menu item that, when it can't be used, says why in a tooltip.
 *
 * TODO: DEV-3560 move `disabledReason` onto the Kobo `Menu.Item`, reachable by keyboard, and delete this
 */
export default function MenuItemWithDisabledReason({
  disabledReason,
  onClick,
  closeMenuOnClick,
  ...props
}: MenuItemWithDisabledReasonProps) {
  const isDisabled = disabledReason !== undefined

  return (
    // The menu dropdown sits above regular tooltips
    <Tooltip label={disabledReason} disabled={!isDisabled} zIndex={KOBO_Z_INDEX.dropdownTooltip}>
      {/* `data-disabled` rather than `disabled`, as a disabled item gets no hover, and so no tooltip. */}
      <Menu.Item
        {...props}
        data-disabled={isDisabled || undefined}
        aria-disabled={isDisabled || undefined}
        closeMenuOnClick={isDisabled ? false : closeMenuOnClick}
        onClick={isDisabled ? undefined : onClick}
      />
    </Tooltip>
  )
}
