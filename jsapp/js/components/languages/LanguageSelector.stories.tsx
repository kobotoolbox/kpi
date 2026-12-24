import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { useArgs } from 'storybook/preview-api'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import environmentMock from '#/endpoints/environment.mocks'
import languagesMock from '#/endpoints/languages.mocks'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import LanguageSelector from '../languages/LanguageSelector'

const SELECT_LABEL = 'Select a language'
const CLEAR_BUTTON_SELECTOR = 'button.language-selector-clear-button'

const meta: Meta<typeof LanguageSelector> = {
  title: 'Components/LanguageSelector',
  component: LanguageSelector,
  decorators: [queryClientDecorator],
  argTypes: {
    required: {
      description: 'A red asterisk after the label',
      control: { type: 'boolean' },
    },
    titleOverride: {
      description: 'Displayed label',
      control: { type: 'text' },
    },
    suggestedLanguages: {
      description: 'List of languages in the "Suggested" group. Must be in the format of a LanguageCode array.',
      control: { type: 'object' },
    },
    hiddenLanguages: {
      description: 'List of languages that will be hidden. Must be in the format of a LanguageCode array.',
      control: { type: 'object' },
    },
    serviceType: {
      description: 'The service the language is being picked for; chooses the help article',
      control: { type: 'select' },
      options: [undefined, 'transcript', 'translation'],
    },
    highlightAutomatic: {
      description: 'Marks languages that support `serviceType` automatically with an icon',
      control: { type: 'boolean' },
    },
  },
  parameters: {
    msw: {
      handlers: [languagesMock, environmentMock],
    },
    a11y: { disable: true },
  },
}

export default meta

type Story = StoryObj<typeof LanguageSelector>

export const Default: Story = {
  args: {
    onLanguageChange: fn(),
    required: true,
    titleOverride: SELECT_LABEL,
    suggestedLanguages: ['ar', 'bn'],
    hiddenLanguages: ['', ''],
  },
}

/**
 * This test is searching for "Adangme" language, selecting it, verifying the selection, undoing the selection. Then
 * tests for a non-existent language to verify the help message exists. Finally searches again for "Swedish" and
 * verifys the selection
 */
export const InteractionTest: Story = {
  args: {
    onLanguageChange: fn(),
    required: true,
    titleOverride: SELECT_LABEL,
    suggestedLanguages: ['ar', 'bn'],
    hiddenLanguages: ['', ''],
  },
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement)
    // Mantine renders dropdown options in a portal attached to document.body.
    const page = within(canvasElement.ownerDocument.body)

    // Role exposure differs across Mantine versions and modes.
    // Prefer label, then combobox, then textbox fallback to keep this test stable.
    const findLanguageInput = async () => {
      const byLabel = canvas.queryByLabelText(SELECT_LABEL)
      if (byLabel) {
        return byLabel
      }

      const byCombobox = canvas.queryByRole('combobox')
      if (byCombobox) {
        return byCombobox
      }

      return canvas.findByRole('textbox')
    }

    const findClearButton = () => canvasElement.querySelector(CLEAR_BUTTON_SELECTOR)

    await step('Open selector and search for adangme', async () => {
      const input = await findLanguageInput()
      await userEvent.click(input)
      await userEvent.type(input, 'ada')

      await expect(await page.findByText('Adangme (ada)')).toBeInTheDocument()
    })

    await step('Select Adangme and verify selected value', async () => {
      await userEvent.click(await page.findByText('Adangme (ada)'))

      await waitFor(async () => {
        const input = await findLanguageInput()
        await expect(input).toHaveValue('Adangme (ada)')
      })
    })

    await step('Clear selection and verify nothing is selected', async () => {
      // Clear control is aria-hidden, so role queries cannot find it.
      // LanguageSelector adds a dedicated class to keep this assertion reliable.
      await waitFor(() => {
        const clearButton = findClearButton()
        expect(clearButton).toBeInTheDocument()
      })
      const clearButton = findClearButton()
      if (!clearButton) {
        throw new Error('Language selector clear button not found')
      }
      await userEvent.click(clearButton)

      await waitFor(async () => {
        const input = await findLanguageInput()
        await expect(input).toHaveValue('')
      })
    })

    await step('Search swd and verify not-found message', async () => {
      const input = await findLanguageInput()
      await userEvent.click(input)
      await userEvent.type(input, 'swd')

      await expect(
        await page.findByText('No matching languages found. Try another spelling or language name'),
      ).toBeInTheDocument()
    })

    await step('Search swed and select Swedish', async () => {
      const input = await findLanguageInput()
      await userEvent.clear(input)
      // "swed" phrase is supported by the mock
      await userEvent.type(input, 'swed')

      await expect(await page.findByText('Swedish (sv)')).toBeInTheDocument()
      await userEvent.click(await page.findByText('Swedish (sv)'))

      await waitFor(async () => {
        const selectedInput = await findLanguageInput()
        await expect(selectedInput).toHaveValue('Swedish (sv)')
      })
    })
  },
}

/** Featured languages with transcription services get an icon, both in the dropdown and in the input. */
export const AutomaticServiceHighlight: Story = {
  args: {
    onLanguageChange: fn(),
    titleOverride: SELECT_LABEL,
    serviceType: 'transcript',
    highlightAutomatic: true,
    value: 'en',
  },
  // Controlled like in the app, where the input icon follows `value`
  render: function Render(args) {
    const [, updateArgs] = useArgs()
    return (
      <LanguageSelector
        {...args}
        onLanguageChange={(value) => {
          args.onLanguageChange(value)
          updateArgs({ value })
        }}
      />
    )
  },
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement)
    const page = within(canvasElement.ownerDocument.body)
    const iconName = 'Automatic transcription available'
    const input = canvas.getByLabelText(SELECT_LABEL)
    const getPaddingLeft = () => getComputedStyle(input).paddingLeft
    let paddingWithIcon = ''

    await step('Selected language shows the icon in the input', async () => {
      await expect(await canvas.findByRole('img', { name: iconName })).toBeInTheDocument()
      paddingWithIcon = getPaddingLeft()
    })

    await step('Only languages with services show the icon in the dropdown', async () => {
      await userEvent.click(input)

      const english = await page.findByRole('option', { name: /English \(en\)/ })
      await expect(within(english).getByRole('img', { name: iconName })).toBeInTheDocument()

      const dari = await page.findByRole('option', { name: /Dari \(prs\)/ })
      await expect(within(dari).queryByRole('img')).not.toBeInTheDocument()
    })

    await step('Language without services keeps the icon space, so the text does not shift', async () => {
      await userEvent.click(await page.findByRole('option', { name: /Dari \(prs\)/ }))
      await waitFor(() => expect(input).toHaveValue('Dari (prs)'))
      await expect(canvas.queryByRole('img', { name: iconName })).not.toBeInTheDocument()
      await expect(getPaddingLeft()).toBe(paddingWithIcon)
    })
  },
}
