import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { useState } from 'react'
import { expect, fn, spyOn, userEvent, waitFor, within } from 'storybook/test'
import { actions } from '#/actions'
import { getAssetsRetrieveResponseMock } from '#/api/react-query/manage-projects-and-library-content/msw'
import ModalNew from '#/components/common/ModalNew'
import { QuestionTypeName } from '#/constants'
import type { AssetResponse } from '#/dataInterface'
import CustomReportEditor from './customReportEditor.component'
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

const meta: Meta<typeof CustomReportEditor> = {
  title: 'Features/CustomReportEditor',
  component: CustomReportEditor,
  args: { reportData, onClose: fn() },
  parameters: { a11y: { disable: true } },
  // Wired like in `reports.tsx`
  render: function Render(args) {
    const [isOpened, setIsOpened] = useState(true)
    const [isDeleteConfirmOpen, setIsDeleteConfirmOpen] = useState(false)
    return (
      <ModalNew
        opened={isOpened}
        onClose={() => setIsOpened(false)}
        title='Custom Report'
        size='lg'
        closeOnEscape={!isDeleteConfirmOpen}
      >
        <CustomReportEditor {...args} onDeleteConfirmChange={setIsDeleteConfirmOpen} />
      </ModalNew>
    )
  },
}

export default meta

type Story = StoryObj<typeof CustomReportEditor>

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
  play: async ({ canvasElement }) => {
    const screen = within(canvasElement.ownerDocument.body)

    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await screen.findByRole('dialog', { name: 'Delete report?' })
    await userEvent.keyboard('{Escape}')

    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Delete report?' })).not.toBeInTheDocument())
    await expect(screen.getByRole('dialog', { name: 'Custom Report' })).toBeInTheDocument()
  },
}
