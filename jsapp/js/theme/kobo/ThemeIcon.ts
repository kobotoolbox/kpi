import { ThemeIcon, rem } from '@mantine/core'

export const ThemeIconThemeKobo = ThemeIcon.extend({
  vars: (theme, props) => {
    return {
      root: {
        '--ti-size-sm': rem(28),
        '--ti-size-md': rem(32),
        '--ti-size-lg': rem(38),

        ...(props.variant === 'light' && {
          '--ti-color': theme.colors.blue[7],
          '--ti-bg': theme.colors.blue[0],
        }),
        ...(props.variant === 'light-teal' && {
          '--ti-color': theme.colors.teal[4],
          '--ti-bg': theme.colors.teal[1],
        }),
        ...(props.variant === 'transparent' && {
          '--ti-color': theme.colors.blue[7],
        }),
        ...(props.variant === 'danger' && {
          '--ti-color': 'var(--mantine-color-white)',
          '--ti-bg': theme.colors.red[7],
        }),
        ...(props.variant === 'danger-secondary' && {
          '--ti-color': theme.colors.red[8],
          '--ti-bg': theme.colors.red[0],
        }),
      },
    }
  },
})
