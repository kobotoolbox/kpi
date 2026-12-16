// eslint-disable-next-line no-restricted-imports -- Theme extender must import Mantine primitive directly.
import { Code } from '@mantine/core'

export const CodeThemeKobo = Code.extend({
  vars: (theme) => ({
    root: {
      // Mantine's default `gray-0` barely shows on white.
      '--code-bg': theme.colors.gray[1],
    },
  }),
})
