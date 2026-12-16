import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, within } from 'storybook/test'
import { getAssetsRetrieveResponseMock } from '#/api/react-query/manage-projects-and-library-content/msw'
import { MetaQuestionTypeName, QuestionTypeName } from '#/constants'
import type { AssetResponse } from '#/dataInterface'
import assetDataFactory from '#/endpoints/assetData.factory'
import SubmissionDataTable from './submissionDataTable'

const ageQuestion = { $kuid: 'q1', type: QuestionTypeName.integer, name: 'age', label: ['Age'], required: false }

const assetWithStartGeopoint = getAssetsRetrieveResponseMock({
  content: {
    survey: [ageQuestion, { $kuid: 'meta1', type: MetaQuestionTypeName['start-geopoint'], name: 'start-geopoint' }],
    choices: [],
  },
}) as unknown as AssetResponse

const assetWithoutStartGeopoint = getAssetsRetrieveResponseMock({
  content: { survey: [ageQuestion], choices: [] },
}) as unknown as AssetResponse

// Kola Superdeep Borehole SG-3, the very bottom of it
const submissionWithStartGeopoint = assetDataFactory(1, { age: '42', 'start-geopoint': '69.3961 30.6086 -12262 5' })

const meta: Meta<typeof SubmissionDataTable> = {
  title: 'Components/SubmissionDataTable',
  component: SubmissionDataTable,
  tags: ['!autodocs'],
  args: {
    translationIndex: 0,
  },
}

export default meta

type Story = StoryObj<typeof SubmissionDataTable>

export const WithStartGeopoint: Story = {
  args: {
    asset: assetWithStartGeopoint,
    submissionData: submissionWithStartGeopoint,
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await expect(canvas.getByText('start geopoint')).toBeInTheDocument()
    // A cell of its own means the points table, not the raw string
    await expect(canvas.getByRole('cell', { name: '30.6086' })).toBeInTheDocument()
  },
}

export const WithEmptyStartGeopoint: Story = {
  args: {
    asset: assetWithStartGeopoint,
    submissionData: assetDataFactory(1, { age: '42', 'start-geopoint': '' }),
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await expect(canvas.getByText('start geopoint')).toBeInTheDocument()
    await expect(canvas.queryByRole('table')).not.toBeInTheDocument()
  },
}

/** The form has since dropped `start-geopoint`, but this submission still carries it. */
export const StartGeopointFromOlderFormVersion: Story = {
  args: {
    asset: assetWithoutStartGeopoint,
    submissionData: submissionWithStartGeopoint,
  },
  play: WithStartGeopoint.play,
}

/** A deleted text question that happened to be called `start-geopoint`. */
export const DeletedQuestionNamedStartGeopoint: Story = {
  args: {
    asset: assetWithoutStartGeopoint,
    submissionData: assetDataFactory(1, { age: '42', 'start-geopoint': 'near the village' }),
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)

    await expect(canvas.getByText('near the village')).toBeInTheDocument()
    await expect(canvas.queryByRole('table')).not.toBeInTheDocument()
  },
}
