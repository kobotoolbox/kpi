import { ModalsProvider } from '@mantine/modals'
import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { withRouter } from 'storybook-addon-remix-react-router'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import type { AssetContentSurveyItem } from '#/api/models/assetContentSurveyItem'
import { getApiV2AssetsRetrieveResponseMock } from '#/api/react-query/manage-projects-and-library-content/msw'
import ButtonNew from '#/components/common/ButtonNew'
import { QuestionTypeName } from '#/constants'
import type { AssetResponse } from '#/dataInterface'
import { assetPatchMock } from '#/endpoints/asset.mocks'
import { withMinHeightWrapper } from '#/storybookUtils'
import { KOBO_MODAL_SHARED_PROPS } from '#/theme/kobo/Modal'
import { openFormLanguagesModal } from './index'

const mockAssetUid = 'storyFormLanguagesManagerUid'
const onAssetPatched = fn()

function buildInitialAsset(questionCount = 3): AssetResponse {
  const survey: AssetContentSurveyItem[] = Array.from({ length: questionCount }, (_, idx) => {
    const index = idx + 1
    return {
      $kuid: `kuid_question_${index}`,
      type: QuestionTypeName.text,
      name: `question_${index}`,
      $autoname: `question_${index}`,
      label: [`Question ${index}`],
    }
  })

  // Cast Orval Asset to legacy AssetResponse (see DataTableWrapper.stories.tsx for details)
  return getApiV2AssetsRetrieveResponseMock({
    uid: mockAssetUid,
    name: 'Storybook Form Languages',
    content: {
      schema: '1',
      translated: ['label'],
      translations: [null],
      survey,
      choices: [],
      settings: {},
    },
  }) as unknown as AssetResponse
}

function createAssetPatchHandler(initialAsset: AssetResponse) {
  onAssetPatched.mockClear()

  return assetPatchMock<{ content?: string; name?: string }>({
    asset: initialAsset,
    applyPatch: (asset, payload) => {
      if (payload.name) {
        asset.name = payload.name
      }

      if (payload.content) {
        asset.content = JSON.parse(payload.content)
      }
    },
    // Snapshot every PATCH so assertions can inspect what got saved.
    onPatch: (asset) => {
      onAssetPatched(asset)
    },
  })
}

function StoryTrigger(args: { asset: AssetResponse }) {
  return (
    <ButtonNew
      onClick={() => {
        openFormLanguagesModal(args.asset)
      }}
    >
      Open FormLanguagesManager
    </ButtonNew>
  )
}

const meta: Meta<typeof StoryTrigger> = {
  title: 'Features/FormLanguagesManager',
  component: StoryTrigger,
  args: {
    asset: buildInitialAsset(),
  },
  // Keep both providers in one decorator so modals opened via `modals.open`
  // inherit the same React Query context used by the story.
  decorators: [
    withMinHeightWrapper(720),
    (Story) => {
      const queryClient = new QueryClient({
        defaultOptions: {
          queries: {
            retry: false,
            staleTime: 0,
            refetchOnWindowFocus: false,
          },
        },
      })

      return (
        <QueryClientProvider client={queryClient}>
          <ModalsProvider
            modalProps={{
              ...KOBO_MODAL_SHARED_PROPS,
              withinPortal: false,
              lockScroll: false,
            }}
          >
            <Story />
          </ModalsProvider>
        </QueryClientProvider>
      )
    },
    // Outermost, since `FormLanguagesManager` uses `useBlocker`, which needs a data router
    withRouter,
  ],
  parameters: {
    msw: {
      handlers: [createAssetPatchHandler(buildInitialAsset())],
    },
    a11y: { disable: true },
  },
}

export default meta

type Story = StoryObj<typeof StoryTrigger>
type PlayContext = Parameters<NonNullable<Story['play']>>[0]

/** Names the default language, adds French and opens its translations table. */
async function openFrenchTranslations({ canvasElement, step }: PlayContext) {
  onAssetPatched.mockClear()

  const canvas = within(canvasElement)
  // The modal renders outside the canvas.
  const page = within(document.body)

  await step('Open the manager modal', async () => {
    await userEvent.click(canvas.getByRole('button', { name: 'Open FormLanguagesManager' }))
    await page.findByRole('dialog', { name: 'Manage Languages' })
  })

  await step('Set default language', async () => {
    await userEvent.type(await page.findByRole('textbox', { name: 'Default language name' }), 'English')
    await userEvent.type(page.getByRole('textbox', { name: 'Default language code' }), 'en')
    await userEvent.click(page.getByRole('button', { name: 'Set' }))
  })

  await step('Add another language', async () => {
    await userEvent.click(await page.findByRole('button', { name: 'Add language' }))
    await userEvent.type(page.getByRole('textbox', { name: 'Language name' }), 'French')
    await userEvent.type(page.getByRole('textbox', { name: 'Language code' }), 'fr')
    await userEvent.click(page.getByRole('button', { name: 'Add' }))
  })

  await step('Open translations table', async () => {
    // Scope to the French card, not the default language's.
    const frenchCard = (await page.findByText('French (fr)')).closest('div[data-with-border="true"]')
    await expect(frenchCard).not.toBeNull()

    await userEvent.click(within(frenchCard as HTMLElement).getByRole('button', { name: 'Update translations' }))
    await page.findByText('Question 1')
  })

  return page
}

/** Types a translation for question `questionNumber`, saves, and waits for the PATCH. */
async function translateAndSave(page: ReturnType<typeof within>, questionNumber: number, translation: string) {
  // Scope to the row, not another question's textarea.
  const row = page.getByText(`Question ${questionNumber}`).closest('tr')
  const textarea = within(row as HTMLElement).getByRole('textbox')

  await userEvent.type(textarea, translation)
  await expect(textarea).toHaveValue(translation)
  await userEvent.click(page.getByRole('button', { name: '* Save Changes' }))

  // MSW can be slower than the 1s default on a busy CI machine.
  await waitFor(() => expect(getSavedFrenchLabel(questionNumber)).toBe(translation), { timeout: 10000 })
}

/** Question's French label in the latest PATCH, `undefined` before any. */
function getSavedFrenchLabel(questionNumber: number) {
  const savedAsset = onAssetPatched.mock.lastCall?.[0] as AssetResponse | undefined
  const question = savedAsset?.content?.survey?.find((item) => item.name === `question_${questionNumber}`)
  return (question?.label as Array<string | null> | undefined)?.[1]
}

/** Opens the modal from a minimal story shell without extra interactions. */
export const Default: Story = {}

/** Walks the workflow: name the default language, add another, translate, save. */
export const BasicFlow: Story = {
  play: async (context) => {
    const page = await openFrenchTranslations(context)

    await context.step('Translate a question and save', () => translateAndSave(page, 1, 'Nom'))
  },
}

/** Edits a row on page two, which must save to its own question. */
export const EditOnSecondPage: Story = {
  args: {
    asset: buildInitialAsset(11),
  },
  play: async (context) => {
    const page = await openFrenchTranslations(context)

    await context.step('Go to the second page', async () => {
      // Pagination buttons have no label, only an icon.
      const dialog = page.getByRole('dialog', { name: 'Manage Languages' })
      const nextPageButton = dialog.querySelector('footer .k-icon-angle-right')?.closest('button')
      await expect(nextPageButton).not.toBeNull()

      await userEvent.click(nextPageButton as HTMLButtonElement)
      await page.findByText('Question 11')
    })

    await context.step('Translate a question and save', async () => {
      await translateAndSave(page, 11, 'Onze')
      // Page two starts at row 10, so a page-relative index would land on question 1.
      await expect(getSavedFrenchLabel(1)).toBeNull()
    })
  },
}
