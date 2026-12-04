// eslint-disable-next-line no-restricted-imports -- Theme extender must import Mantine primitive directly.
import { ActionIcon, rem } from '@mantine/core'
import classes from './ActionIcon.module.css'

export const ActionIconThemeKobo = ActionIcon.extend({
  classNames: classes,
  vars: (theme, props) => {
    return {
      root: {
        // Icon buttons follow the button heights, so `sm`/`md`/`lg` are kept in sync
        // with `--button-height-*` in Button.ts. `xl` has no button counterpart.
        '--ai-size-sm': rem(28),
        '--ai-size-md': rem(34),
        '--ai-size-lg': rem(40),
        '--ai-size-xl': rem(44),

        ...(props.variant === 'light' && {
          '--ai-color': theme.colors.blue[7],
          '--ai-bg': theme.colors.blue[0],
          '--ai-hover': theme.colors.blue[1],
        }),
        ...(props.variant === 'light-gray' && {
          '--ai-color': theme.colors.gray[7],
          '--ai-bg': theme.colors.gray[1],
          '--ai-hover': theme.colors.gray[2],
        }),
        ...(props.variant === 'outline' && {
          '--ai-color': theme.colors.gray[7],
          '--ai-bg': theme.white,
          '--ai-bd': '1px solid var(--mantine-color-gray-2)',
          '--ai-hover': theme.colors.gray[1],
        }),
        ...(props.variant === 'transparent' && {
          '--ai-color': theme.colors.blue[7],
          '--ai-hover-color': theme.colors.blue[6],
        }),
        ...(props.variant === 'danger' && {
          '--ai-color': 'var(--mantine-color-white)',
          '--ai-bg': theme.colors.red[7],
          '--ai-hover': theme.colors.red[8],
        }),
        ...(props.variant === 'danger-secondary' && {
          '--ai-color': theme.colors.red[8],
          '--ai-bg': theme.colors.red[0],
          '--ai-hover': theme.colors.red[2],
        }),
      },
    }
  },
})
