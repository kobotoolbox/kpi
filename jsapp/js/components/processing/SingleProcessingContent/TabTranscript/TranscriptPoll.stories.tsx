import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { expect, waitFor, within } from 'storybook/test'
import type { DataResponse } from '#/api/models/dataResponse'
import { getAssetsRetrieveResponseMock } from '#/api/react-query/manage-projects-and-library-content/msw'
import {
  getAssetsAttachmentsAudioDurationCreateMockHandler,
  getAssetsDataSupplementRetrieveMockHandler,
} from '#/api/react-query/survey-data/msw'
import type { AssetResponse } from '#/dataInterface'
import assetDataFactory from '#/endpoints/assetData.factory'
import { queryClientDecorator } from '#/query/queryClient.mocks'
import TranscriptPoll from './TranscriptPoll'
import { buildAutomaticTranscriptSupplement, buildAutomaticTranscriptVersion } from './transcript.mocks'

const XPATH = 'Record_a_sound'
// Ten hours of audio. Transcribing it is estimated at 2177 s ("about 37 minutes"), so each 1% lasts about 22 s and
// the percentage holds still while a snapshot is taken.
const TEN_HOURS = 36000

const asset = getAssetsRetrieveResponseMock({ uid: 'transcript-poll-asset' }) as unknown as AssetResponse

const submission = assetDataFactory(1, {
  [XPATH]: 'recording.wav',
  _attachments: [
    {
      uid: 'att1',
      question_xpath: XPATH,
      mimetype: 'audio/wav',
      download_url: '',
      filename: 'user/attachments/recording.wav',
      media_file_basename: 'recording.wav',
      is_deleted: false,
    },
  ],
}) as unknown as DataResponse

/** A transcript whose version was created `secondsAgo` before the story rendered. */
function startedSecondsAgo(secondsAgo: number) {
  const dateCreated = new Date(Date.now() - secondsAgo * 1000).toISOString()
  return buildAutomaticTranscriptSupplement(XPATH, [buildAutomaticTranscriptVersion(dateCreated)])
}

function buildHandlers(seconds: number | null) {
  return [
    getAssetsAttachmentsAudioDurationCreateMockHandler({
      attachments: [{ uid: 'att1', seconds }],
      total: seconds ?? 0,
    }),
    // Only the polling refetches read this. The screen reads its `supplement` arg.
    getAssetsDataSupplementRetrieveMockHandler(startedSecondsAgo(0)),
  ]
}

const meta: Meta<typeof TranscriptPoll> = {
  title: 'Components/Processing_TranscriptPoll',
  component: TranscriptPoll,
  tags: ['!autodocs'],
  decorators: [queryClientDecorator],
  args: { asset, questionXpath: XPATH, submission, activeBulkActions: [] },
  // Dates are relative to the time of rendering, so they're built in a loader rather than at module load.
  render: (args, { loaded }) => <TranscriptPoll {...args} supplement={loaded.supplement} />,
}

export default meta

type Story = StoryObj<typeof TranscriptPoll>

export const Midway: Story = {
  // 66.5% of the estimate, the middle of the 66% step.
  loaders: [() => ({ supplement: startedSecondsAgo(1448) })],
  parameters: { msw: { handlers: buildHandlers(TEN_HOURS) } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByRole('status')).toHaveTextContent('66% complete')
    await expect(canvas.getByText('Estimated time for completion: about 37 minutes')).toBeVisible()
  },
}

export const TakingLongerThanExpected: Story = {
  loaders: [() => ({ supplement: startedSecondsAgo(2500) })],
  parameters: { msw: { handlers: buildHandlers(TEN_HOURS) } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByRole('status')).toHaveTextContent('This is taking longer than expected.')
    await expect(canvas.queryByText(/Estimated time for completion/)).toBeNull()
  },
}

/** The backend couldn't read the audio length, so there's nothing to estimate from. */
export const LengthUnavailable: Story = {
  loaders: [() => ({ supplement: startedSecondsAgo(60) })],
  parameters: { msw: { handlers: buildHandlers(null) } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText('Automatic transcription in progress')).toBeVisible()
    // "…" shows while loading, so wait for it to go rather than asserting straight away.
    await waitFor(() => expect(canvas.queryByText(/Estimated time for completion/)).toBeNull())
    await expect(canvas.queryByRole('status')).toBeNull()
  },
}
