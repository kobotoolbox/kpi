// eslint-disable-next-line no-restricted-imports -- This file is the Kobo wrapper around Mantine Notification.
import { Notification } from '@mantine/core'
import classes from './Notification.module.css'

export const NotificationThemeKobo = Notification.extend({
  classNames: classes,
  defaultProps: {
    closeButtonProps: {
      // Lighter blue for the dark background. CloseButton sets this var inline, so CSS can't override it.
      vars: () => ({ root: { '--cb-hover-color': 'var(--mantine-color-blue-2)' } }),
    },
  },
})
