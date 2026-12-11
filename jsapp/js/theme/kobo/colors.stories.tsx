import { Box, SimpleGrid, Stack, Text, isLightColor } from '@mantine/core'
import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { KOBO_COLORS, type KoboColorName } from './colors'

const meta: Meta = {
  title: 'Design system/Colors',
  tags: ['!autodocs'],
  parameters: { layout: 'fullscreen' },
  decorators: [
    // Legacy styles keep the page white, so paint our own surface for dark mode.
    (Story) => (
      <Box p='md' bg='var(--kobo-color-surface-primary)' c='var(--kobo-color-text-body-primary)'>
        <Story />
      </Box>
    ),
  ],
}

export default meta

type Story = StoryObj

const STEPS = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900]

function PaletteRow({ name }: { name: KoboColorName }) {
  return (
    <Stack gap='xxs'>
      <Text fw={600} tt='capitalize'>
        {name}
      </Text>
      <SimpleGrid cols={10} spacing={0}>
        {KOBO_COLORS[name].map((hex, index) => (
          // Black or white, whichever contrasts more.
          <Stack key={hex} gap={2} p='xs' ta='center' bg={hex} c={isLightColor(hex) ? 'black' : 'white'}>
            <Text fw={600}>{STEPS[index]}</Text>
            <Text size='xs' ff='monospace'>
              {name}.{index}
            </Text>
            <Text size='xs' ff='monospace'>
              {hex}
            </Text>
          </Stack>
        ))}
      </SimpleGrid>
    </Stack>
  )
}

export const AllPalettes: Story = {
  render: () => (
    <Stack gap='xl'>
      {(Object.keys(KOBO_COLORS) as KoboColorName[]).map((name) => (
        <PaletteRow key={name} name={name} />
      ))}
    </Stack>
  ),
}
