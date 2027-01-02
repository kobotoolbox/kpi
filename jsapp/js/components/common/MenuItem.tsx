// eslint-disable-next-line no-restricted-imports -- This file is part of the Kobo wrapper for the component
import { Menu as MenuMantine, Tooltip, createPolymorphicComponent } from '@mantine/core'
import type { MenuItemProps as MenuItemPropsMantine } from '@mantine/core'
import { forwardRef, useId } from 'react'
import type { MouseEvent } from 'react'
import { KOBO_Z_INDEX } from '#/theme/kobo/zIndex'

export interface MenuItemProps extends MenuItemPropsMantine {
  /** Disables the item, showing this as its tooltip. The item can still be focused, so keyboard users get the reason. */
  disabledReason?: string
}

const MenuItem = forwardRef<HTMLButtonElement, MenuItemProps>(({ disabledReason, ...props }, ref) => {
  const reasonId = useId()

  if (!disabledReason) {
    return <MenuMantine.Item {...props} ref={ref} />
  }

  return (
    <>
      <Tooltip
        label={disabledReason}
        events={{ hover: true, focus: true, touch: true }}
        zIndex={KOBO_Z_INDEX.dropdownTooltip}
      >
        <MenuMantine.Item
          {...props}
          ref={ref}
          // In case it's passed along with a reason: arrow keys skip `disabled` items, so the reason would be unreachable
          disabled={undefined}
          aria-disabled
          aria-describedby={reasonId}
          closeMenuOnClick={false}
          // Stops items rendered as links from navigating
          onClick={(event: MouseEvent) => event.preventDefault()}
        />
      </Tooltip>
      {/* The tooltip only exists once open, which is too late for screen readers to read it out on focus */}
      <span id={reasonId} hidden>
        {disabledReason}
      </span>
    </>
  )
})
MenuItem.displayName = 'MenuItem'

export default createPolymorphicComponent<'button', MenuItemProps>(MenuItem)
