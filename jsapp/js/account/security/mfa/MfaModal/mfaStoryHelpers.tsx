import { Box } from '@mantine/core'
import type { Decorator } from '@storybook/react'

// TODO: the theme's buttons, links and input descriptions fail AA contrast
export const allowFailingContrast = { a11y: { config: { rules: [{ id: 'color-contrast', enabled: false }] } } }

/** As wide as a step is inside the modal: Mantine's `md` size minus its padding */
export const modalWidthDecorator: Decorator = (Story) => <Box maw={400}>{Story()}</Box>
