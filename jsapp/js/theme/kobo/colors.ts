import type { MantineColorsTuple } from '@mantine/core'

/**
 * Primitive palettes from Figma. Index 0 is step 50 and index 9 is step 900, so `gray.7` is Figma's `grey/700`.
 * Grey's `white` is not in the scale, use `white` instead.
 */
// biome-ignore format: one palette per line, like the Figma rows.
export const KOBO_COLORS = {
  gray: ['#F7F8FA', '#EDEFF2', '#D2D5DA', '#B6BBC3', '#9AA0AA', '#7F8692', '#656D7A', '#4C5561', '#333A47', '#1F232B'],
  blue: ['#E5F2FF', '#CCE5FF', '#99CBFF', '#66B1FF', '#3397FF', '#0078F3', '#0062C7', '#004D9B', '#00386F', '#002443'],
  teal: ['#EDFAFA', '#D5F5F6', '#AFECEF', '#7EDCE2', '#16BDCA', '#0694A2', '#047481', '#036672', '#05505C', '#013842'],
  red: ['#FEF2F2', '#FEE2E2', '#FECACA', '#FCA5A5', '#F87171', '#D92D20', '#B91C1C', '#991B1B', '#7F1D1D', '#601212'],
  amber: ['#FFF7E6', '#FFEBCC', '#FFD699', '#FFC166', '#FFAC33', '#DC6C00', '#B85A00', '#944800', '#703600', '#4C2400'],
  green: ['#E6F7E6', '#CCEFCC', '#99DF99', '#66CF66', '#33BF33', '#008A00', '#007000', '#005600', '#003C00', '#002200'],
  purple: ['#F4EFFF', '#E7DAFF', '#D3B9FF', '#B88EFF', '#9855FD', '#6D28D9', '#5A1FB3', '#49198F', '#37126A', '#260C4D'],
} satisfies Record<string, MantineColorsTuple>

export type KoboColorName = keyof typeof KOBO_COLORS

/** Semantic tokens from Figma, exposed as `--kobo-color-<name>`. Only these change between light and dark. */
const KOBO_COLOR_TOKENS = {
  'surface-primary': { light: 'var(--mantine-color-white)', dark: 'var(--mantine-color-gray-9)' },
  'surface-secondary': { light: 'var(--mantine-color-gray-0)', dark: 'var(--mantine-color-gray-8)' },
  'input-primary': { light: 'var(--mantine-color-white)', dark: 'rgb(255 255 255 / 10%)' },
  'input-secondary': { light: 'var(--mantine-color-gray-0)', dark: 'var(--mantine-color-gray-8)' },
  'password-input-status': { light: 'var(--mantine-color-gray-1)', dark: 'var(--mantine-color-gray-7)' },
  'text-heading': { light: 'var(--mantine-color-gray-9)', dark: 'var(--mantine-color-white)' },
  'text-body-primary': { light: 'var(--mantine-color-gray-8)', dark: 'var(--mantine-color-gray-0)' },
  'text-body-secondary': { light: 'var(--mantine-color-gray-7)', dark: 'var(--mantine-color-gray-1)' },
  'text-light': { light: 'var(--mantine-color-gray-5)', dark: 'var(--mantine-color-gray-2)' },
  'text-disabled': { light: 'var(--mantine-color-gray-4)', dark: 'var(--mantine-color-gray-3)' },
  'text-error': { light: 'var(--mantine-color-red-5)', dark: 'var(--mantine-color-red-4)' },
  'text-warning': { light: 'var(--mantine-color-amber-5)', dark: 'var(--mantine-color-amber-4)' },
  'text-success': { light: 'var(--mantine-color-green-5)', dark: 'var(--mantine-color-green-4)' },
  'border-primary': { light: 'var(--mantine-color-gray-2)', dark: 'var(--mantine-color-gray-6)' },
} as const

type ColorScheme = 'light' | 'dark'

/**
 * Points Mantine's own semantic vars at our tokens, so stock components match Figma. `--mantine-color-text` is
 * left out on purpose: next to gray/800 text, blue/500 links are too similar in lightness (2.7:1, needs 3:1)
 * to tell apart without an underline.
 */
const MANTINE_SEMANTIC_VARS = {
  '--mantine-color-body': 'var(--kobo-color-surface-primary)',
  '--mantine-color-dimmed': 'var(--kobo-color-text-light)',
  '--mantine-color-disabled-color': 'var(--kobo-color-text-disabled)',
  '--mantine-color-error': 'var(--kobo-color-text-error)',
  '--mantine-color-default-border': 'var(--kobo-color-border-primary)',
}

/** CSS vars for one color scheme, for `cssVariablesResolver`. */
export function getColorSchemeVars(scheme: ColorScheme): Record<string, string> {
  const tokenVars = Object.entries(KOBO_COLOR_TOKENS).map(([name, values]) => [`--kobo-color-${name}`, values[scheme]])
  // Mantine sets these per scheme, so ours must be per scheme too to override them.
  return { ...Object.fromEntries(tokenVars), ...MANTINE_SEMANTIC_VARS }
}
