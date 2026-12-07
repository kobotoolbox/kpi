import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, spyOn, userEvent, waitFor, within } from 'storybook/test'
import { actions } from '#/actions'
import { getAssetsRetrieveResponseMock } from '#/api/react-query/manage-projects-and-library-content/msw'
import { QuestionTypeName } from '#/constants'
import type { AssetResponse } from '#/dataInterface'
import CustomReportModal from './customReportModal.component'
import { reportStyleFactory, reportsResponseDataFactory } from './reports.factory'
import type { CustomReportSettings, ReportsResponse } from './reportsConstants'

const reportData: ReportsResponse[] = Array.from({ length: 12 }, (_, idx) => {
  return {
    name: `question_${idx + 1}`,
    kuid: `kuid_question_${idx + 1}`,
    row: { type: QuestionTypeName.select_one, label: [`Question ${idx + 1}`] },
    data: reportsResponseDataFactory(),
    style: reportStyleFactory(),
  }
})

const existingReport: CustomReportSettings = {
  crid: 'storyCrid',
  name: 'Household summary',
  questions: ['question_2', 'question_5'],
  reportStyle: reportStyleFactory(),
}

// Cast Orval Asset to legacy AssetResponse (see DataTableWrapper.stories.tsx for details)
function buildAsset(reportCustom: Record<string, CustomReportSettings>) {
  return getAssetsRetrieveResponseMock({
    uid: 'storyCustomReportUid',
    report_custom: reportCustom,
  }) as unknown as AssetResponse
}

const meta: Meta<typeof CustomReportModal> = {
  title: 'Features/CustomReportModal',
  component: CustomReportModal,
  args: { opened: true, onClose: fn(), reportData },
  parameters: { a11y: { disable: true } },
}

export default meta

type Story = StoryObj<typeof CustomReportModal>

export const NewReport: Story = {
  args: {
    asset: buildAsset({}),
    customReport: { ...existingReport, name: '', questions: [] },
  },
}

/** Saved report, so "Delete" is shown too. */
export const ExistingReport: Story = {
  args: {
    asset: buildAsset({ [existingReport.crid]: existingReport }),
    customReport: existingReport,
  },
}

const reportWithMissingQuestion: CustomReportSettings = {
  ...existingReport,
  questions: [...existingReport.questions, 'question_without_data'],
}

/** A saved question can be missing from the list (no data yet). Editing others must not drop it. */
export const KeepsQuestionsWithoutData: Story = {
  args: {
    asset: buildAsset({ [existingReport.crid]: reportWithMissingQuestion }),
    customReport: reportWithMissingQuestion,
  },
  play: async ({ canvasElement }) => {
    const setCustom = spyOn(actions.reports, 'setCustom').mockImplementation(() => {})
    // Modal renders in a portal, outside of canvas
    const screen = within(canvasElement.ownerDocument.body)

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Question 1' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    const savedReports = setCustom.mock.calls[0][1] as Record<string, CustomReportSettings>
    await expect(savedReports[existingReport.crid].questions).toEqual(
      expect.arrayContaining(['question_without_data', 'question_1', 'question_2', 'question_5']),
    )
  },
}

/** Escape in the delete confirmation must not close the editor too, or unsaved edits are lost. */
export const EscapeClosesOnlyConfirmation: Story = {
  args: ExistingReport.args,
  play: async ({ args, canvasElement }) => {
    const screen = within(canvasElement.ownerDocument.body)

    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await screen.findByRole('dialog', { name: 'Delete report?' })
    await userEvent.keyboard('{Escape}')

    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Delete report?' })).not.toBeInTheDocument())
    await expect(args.onClose).not.toHaveBeenCalled()
  },
}
