import { createTheme, rem } from '@mantine/core'
import type { CSSVariablesResolver } from '@mantine/core'
import { ActionIconThemeKobo } from './ActionIcon'
import { AlertThemeKobo } from './Alert'
import { AutocompleteThemeKobo } from './Autocomplete'
import { ButtonThemeKobo } from './Button'
import { CheckboxThemeKobo } from './Checkbox'
import { CloseButtonThemeKobo } from './CloseButton'
import { CodeThemeKobo } from './Code'
import { DividerThemeKobo } from './Divider'
import { DropzoneThemeKobo } from './Dropzone'
import { InputThemeKobo } from './Input'
import { InputBaseThemeKobo } from './InputBase'
import { InputWrapperThemeKobo } from './InputWrapper'
import { LoaderThemeKobo } from './Loader'
import { MenuThemeKobo } from './Menu'
import { ModalThemeKobo } from './Modal'
import { MultiSelectThemeKobo } from './MultiSelect'
import { NotificationThemeKobo } from './Notification'
import { NumberInputThemeKobo } from './NumberInput'
import { PaperThemeKobo } from './Paper'
import { PasswordInputThemeKobo } from './PasswordInput'
import { PillThemeKobo } from './Pill'
import { RadioThemeKobo } from './Radio'
import { ScrollAreaThemeKobo } from './ScrollArea'
import { SelectThemeKobo } from './Select'
import { SwitchThemeKobo } from './Switch'
import { TableThemeKobo } from './Table'
import { TabsThemeKobo } from './Tabs'
import { TagsInputThemeKobo } from './TagsInput'
import { TextareaThemeKobo } from './Textarea'
import { ThemeIconThemeKobo } from './ThemeIcon'
import { TooltipThemeKobo } from './Tooltip'
import { KOBO_COLORS, getColorSchemeVars } from './colors'
import { KOBO_Z_INDEX, KOBO_Z_INDEX_CSS_VARS } from './zIndex'

export const cssVariablesResolverKobo: CSSVariablesResolver = () => {
  return {
    variables: {
      '--kobo-z-index-modal-overlay': String(KOBO_Z_INDEX.modalOverlay),
      '--kobo-z-index-modal': String(KOBO_Z_INDEX.modal),
      '--kobo-z-index-tooltip': String(KOBO_Z_INDEX.tooltip),
      '--kobo-z-index-nested-modal-overlay': String(KOBO_Z_INDEX.nestedModalOverlay),
      '--kobo-z-index-nested-modal': String(KOBO_Z_INDEX.nestedModal),
      '--kobo-z-index-dropdown': String(KOBO_Z_INDEX.dropdown),
      '--kobo-focus-ring-color': 'var(--mantine-primary-color-filled)',
      '--kobo-focus-ring-color-danger': 'var(--mantine-color-red-7)',
      '--kobo-focus-ring-width': '2px',
      '--kobo-focus-ring-offset': '2px',
      '--kobo-focus-ring': 'var(--kobo-focus-ring-width) solid var(--kobo-focus-ring-color)',
      '--kobo-choice-control-disabled-bg': 'var(--mantine-color-gray-0)',
      '--kobo-choice-control-disabled-border': 'var(--mantine-color-gray-3)',
      '--kobo-choice-control-disabled-icon': 'var(--mantine-color-gray-4)',
      '--kobo-choice-control-disabled-label': 'var(--mantine-color-gray-5)',
    },
    light: getColorSchemeVars('light'),
    dark: getColorSchemeVars('dark'),
  }
}

export const themeKobo = createTheme({
  focusRing: 'auto',
  primaryColor: 'blue',
  primaryShade: 5,
  colors: KOBO_COLORS,

  // Typography
  scale: 16 / 14, // Because old ways set base font to 14px instead of standard 16px.
  fontFamily: '"Roboto", sans-serif',
  fontFamilyMonospace: 'Roboto Mono, monospace',
  fontSizes: {
    xs: rem(12),
    sm: rem(13), // TODO: For now implied from button sizes.
    md: rem(14), // TODO: For now implied from button sizes.
    lg: rem(16),
    xl: rem(18),
  },
  // Kobo uses 20+ different line-heights in different units. TODO: standardize and use mantine config.
  lineHeights: {},
  headings: {
    fontWeight: '500',
  },
  // headings: {
  //   fontFamily: '"Roboto", sans-serif',
  // },

  defaultRadius: 'md',
  radius: {
    xs: '2px',
    sm: '4px',
    md: '6px',
    lg: '10px',
    xl: '14px',
  },

  spacing: {
    xxs: '8px',
    // Mantine's scale jumps 20px -> 32px, leaving no 24px rung for our designs. `xl` fills it and
    // `xxl` keeps the 32px that used to be `xl`, so both values stay reachable.
    xl: rem(24),
    xxl: rem(32),
  },

  other: {
    zIndex: KOBO_Z_INDEX,
    zIndexCssVars: KOBO_Z_INDEX_CSS_VARS,
  },

  // Note: please keep this list in abc order <3
  components: {
    ActionIcon: ActionIconThemeKobo,
    Alert: AlertThemeKobo,
    Autocomplete: AutocompleteThemeKobo,
    Button: ButtonThemeKobo,
    Checkbox: CheckboxThemeKobo,
    CloseButton: CloseButtonThemeKobo,
    Code: CodeThemeKobo,
    Divider: DividerThemeKobo,
    Dropzone: DropzoneThemeKobo,
    Input: InputThemeKobo,
    InputBase: InputBaseThemeKobo,
    InputWrapper: InputWrapperThemeKobo,
    Loader: LoaderThemeKobo,
    Menu: MenuThemeKobo,
    Modal: ModalThemeKobo,
    MultiSelect: MultiSelectThemeKobo,
    Notification: NotificationThemeKobo,
    NumberInput: NumberInputThemeKobo,
    Paper: PaperThemeKobo,
    PasswordInput: PasswordInputThemeKobo,
    Pill: PillThemeKobo,
    Radio: RadioThemeKobo,
    ScrollArea: ScrollAreaThemeKobo,
    Select: SelectThemeKobo,
    Switch: SwitchThemeKobo,
    Table: TableThemeKobo,
    Tabs: TabsThemeKobo,
    TagsInput: TagsInputThemeKobo,
    Textarea: TextareaThemeKobo,
    ThemeIcon: ThemeIconThemeKobo,
    Tooltip: TooltipThemeKobo,
  },
})
