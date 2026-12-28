import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { getAssetsRetrieveResponseMock } from '#/api/react-query/manage-projects-and-library-content/msw'
import {
  getAssetsDataBulkPartialUpdateMockHandler,
  getAssetsDataBulkPartialUpdateResponseMock,
} from '#/api/react-query/survey-data/msw'
import { QuestionTypeName } from '#/constants'
import type { AssetResponse } from '#/dataInterface'
import assetDataFactory from '#/endpoints/assetData.factory'
import BulkEditSubmissionsForm from './bulkEditSubmissionsForm'

const asset = getAssetsRetrieveResponseMock({
  uid: 'bulk-edit-asset',
  content: {
    survey: [
      { type: QuestionTypeName.text, $kuid: 'nam1', label: ['Your name'], $xpath: 'Your_name', $autoname: 'Your_name' },
      {
        type: QuestionTypeName.calculate,
        $kuid: 'uid1',
        calculation: 'once(now())',
        $xpath: 'unique_id',
        $autoname: 'unique_id',
      },
    ],
  },
}) as unknown as AssetResponse

const bulkPatchPayload = fn()

const meta: Meta<typeof BulkEditSubmissionsForm> = {
  title: 'Features/BulkEditSubmissionsForm',
  component: BulkEditSubmissionsForm,
  args: {
    asset,
    data: [
      assetDataFactory(1, { Your_name: 'Ada', unique_id: 'ID-1765900000' }),
      assetDataFactory(2, { Your_name: 'Grace', unique_id: 'ID-1765900001' }),
    ],
    selectedSubmissions: ['1', '2'],
    onSelectedQuestionChange: fn(),
    onRequestClose: fn(),
  },
  beforeEach: () => {
    bulkPatchPayload.mockClear()
  },
  parameters: {
    // TODO: the legacy help link and primary button colors fail AA contrast.
    a11y: { config: { rules: [{ id: 'color-contrast', enabled: false }] } },
    msw: {
      handlers: [
        getAssetsDataBulkPartialUpdateMockHandler(async ({ request }) => {
          // jQuery sends the JSON as a form-encoded `payload` field.
          bulkPatchPayload(JSON.parse(new URLSearchParams(await request.text()).get('payload')!))
          return getAssetsDataBulkPartialUpdateResponseMock({ failures: 0 })
        }),
      ],
    },
  },
}

export default meta
type Story = StoryObj<typeof meta>

export const EditCalculation: Story = {
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    const row = canvas.getByText('unique_id').closest('tr')!

    await userEvent.click(within(row).getByRole('button', { name: 'Edit' }))
    await userEvent.type(canvas.getByRole('textbox'), 'ID-1600000000')
    await userEvent.click(canvas.getByRole('button', { name: 'Save' }))
    await userEvent.click(canvas.getByRole('button', { name: 'Confirm & close' }))

    await waitFor(() => expect(args.onRequestClose).toHaveBeenCalled())
    await expect(bulkPatchPayload).toHaveBeenCalledWith({
      submission_ids: ['1', '2'],
      data: { unique_id: 'ID-1600000000' },
    })
  },
}
