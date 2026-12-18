import { Box } from '@mantine/core'
import { ModalsProvider } from '@mantine/modals'
import type { Meta, StoryObj } from '@storybook/react-webpack5'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import {
  getAssetsAttachmentsAudioDurationCreateMockHandler,
  getAssetsAttachmentsDestroyMockHandler,
} from '#/api/react-query/survey-data/msw'
import { QuestionTypeName, SUPPLEMENTAL_DETAILS_PROP } from '#/constants'
import type { AssetResponse, SubmissionAttachment, SubmissionResponse, SurveyChoice, SurveyRow } from '#/dataInterface'
import assetDataFactory from '#/endpoints/assetData.factory'
import { KOBO_MODAL_SHARED_PROPS } from '#/theme/kobo/Modal'
import { AudioDurationsProvider } from '../AudioDurationsContext'
import {
  simpleSurvey,
  simpleSurveyAsset,
  simpleSurveyChoices,
  simpleSurveySubmission,
  simpleSurveySubmissionEmpty,
} from '../submissionUtils.mocks'
import DataTableCell from './index'

const transcriptColumnKey = `${SUPPLEMENTAL_DETAILS_PROP}/What_is_your_opinion/transcript_fr`

// Offline-safe media payloads for stories. They avoid network requests so
// Chromatic remains deterministic.
const TINY_IMAGE_DATA_URI =
  "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12'%3E%3Crect width='12' height='12' fill='%2300A3E0'/%3E%3C/svg%3E"
const TINY_AUDIO_DATA_URI = 'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAESsAACJWAAACABAAZGF0YQAAAAA='
const TINY_VIDEO_DATA_URI = 'data:video/mp4;base64,AAAAIGZ0eXBpc29tAAACAGlzb20='

function buildMediaQuestion(type: QuestionTypeName, xpath: string, label: string, kuid: string) {
  return {
    type,
    $kuid: kuid,
    $autoname: xpath,
    $xpath: xpath,
    label: [label],
  } as const
}

function buildMediaSubmission(xpath: string, filename: string, mimetype: string, downloadUrl: string, uid: string) {
  const attachment: SubmissionAttachment = {
    download_url: downloadUrl,
    download_medium_url: downloadUrl,
    download_small_url: downloadUrl,
    download_large_url: downloadUrl,
    mimetype,
    filename: `attachments/${filename}`,
    media_file_basename: filename,
    question_xpath: xpath,
    uid,
    is_deleted: false,
  }

  return {
    ...simpleSurveySubmission,
    [xpath]: filename,
    _attachments: [attachment],
  } as SubmissionResponse
}

const supplementalSubmission = {
  ...simpleSurveySubmission,
  [SUPPLEMENTAL_DETAILS_PROP]: {
    What_is_your_opinion: {
      transcript: {
        languageCode: 'fr',
        value:
          "La collecte de données humanitaires est essentielle pour évaluer les besoins réels des populations touchées par des crises. Les organisations utilisent souvent des outils numériques pour recueillir des informations précises en temps réel sur le terrain. Il est crucial de respecter la protection des données personnelles afin de garantir la sécurité des bénéficiaires vulnérables. Une analyse rigoureuse de ces statistiques permet d'optimiser la distribution de l'aide alimentaire et médicale. Enfin, la collaboration entre les différentes agences internationales renforce l'efficacité de l'intervention humanitaire globale.",
      },
    },
  },
} as SubmissionResponse

// Well past the 10240 characters at which Safari stops painting an ellipsis-trimmed line
const longResponse = `Alors bonjour docteur, je vais vous expliquer la situation de notre communauté. ${"La collecte de données humanitaires est essentielle pour évaluer les besoins réels des populations touchées par des crises. Une analyse rigoureuse de ces statistiques permet d'optimiser la distribution de l'aide alimentaire et médicale. ".repeat(
  60,
)}`

const longTranscriptSubmission = {
  ...simpleSurveySubmission,
  [SUPPLEMENTAL_DETAILS_PROP]: {
    What_is_your_opinion: {
      transcript: {
        languageCode: 'fr',
        value: longResponse,
      },
    },
  },
} as SubmissionResponse

// Submission with unaccepted automatic transcript - shows Review button
const unacceptedTranscriptSubmission = assetDataFactory(1, {
  [SUPPLEMENTAL_DETAILS_PROP]: {
    What_is_your_opinion: {
      transcript: {
        languageCode: 'fr',
        pendingReview: true,
        regionCode: null,
      },
    },
  },
})

const missingAttachmentQuestion = {
  type: QuestionTypeName.image,
  $kuid: 'missingImageQuestion',
  $autoname: 'Missing_photo',
  $xpath: 'Missing_photo',
  label: ['Missing photo'],
} as const

const missingAttachmentSubmission = {
  ...simpleSurveySubmission,
  Missing_photo: 'missing-photo.jpg',
  _attachments: [],
} as SubmissionResponse

const imageQuestion = buildMediaQuestion(QuestionTypeName.image, 'Photo_question', 'Photo question', 'imageQuestion')
const audioQuestion = buildMediaQuestion(QuestionTypeName.audio, 'Audio_question', 'Audio question', 'audioQuestion')
const videoQuestion = buildMediaQuestion(QuestionTypeName.video, 'Video_question', 'Video question', 'videoQuestion')

const imageSubmission = buildMediaSubmission(
  'Photo_question',
  'tiny-image.svg',
  'image/svg+xml',
  TINY_IMAGE_DATA_URI,
  'attachment-image-1',
)

const audioSubmission = buildMediaSubmission(
  'Audio_question',
  'tiny-audio.wav',
  'audio/wav',
  TINY_AUDIO_DATA_URI,
  'attachment-audio-1',
)

const audioDurationMockHandler = getAssetsAttachmentsAudioDurationCreateMockHandler({
  attachments: [{ uid: 'attachment-audio-1', seconds: 232 }],
  total: 232,
})

const videoSubmission = buildMediaSubmission(
  'Video_question',
  'tiny-video.mp4',
  'video/mp4',
  TINY_VIDEO_DATA_URI,
  'attachment-video-1',
)

// These two model a question renamed after the submission came in: response and
// attachment still sit under the old path, so the column gets no `question` and the
// attachment mimetype is the only clue left about its type.
const renamedImageSubmission = buildMediaSubmission(
  'Photo_question_v1',
  'tiny-image.svg',
  'image/svg+xml',
  TINY_IMAGE_DATA_URI,
  'attachment-renamed-image-1',
)

const renamedAudioSubmission = buildMediaSubmission(
  'Audio_question_v1',
  'tiny-audio.wav',
  'audio/wav',
  TINY_AUDIO_DATA_URI,
  'attachment-renamed-audio-1',
)

const renamedChoicesQuestion: SurveyRow = {
  type: QuestionTypeName.select_multiple,
  $kuid: 'renamedChoicesQuestion',
  $autoname: 'Favourite_animals',
  $xpath: 'Favourite_animals',
  label: ['Favourite animals'],
  select_from_list_name: 'animals_list',
}

// Choices 'a' and 'b' were renamed to 'a1' and 'b1', so only
// the new names exist in the choice list below while the submission still holds
// the old ones.
const renamedChoices: SurveyChoice[] = [
  { name: 'a1', label: ['Whale'], list_name: 'animals_list', $autovalue: 'a1', $kuid: 'whaleChoice' },
  { name: 'b1', label: ['Frog'], list_name: 'animals_list', $autovalue: 'b1', $kuid: 'frogChoice' },
  { name: 'c', label: ['Crocodile'], list_name: 'animals_list', $autovalue: 'c', $kuid: 'crocodileChoice' },
]

const renamedChoicesSubmission = assetDataFactory(1, { Favourite_animals: 'a b c' })

const meta: Meta<typeof DataTableCell> = {
  title: 'Components/DataTableCell',
  component: DataTableCell,
  // Only reaches the user as "Submission 1 of 2" in the media preview title, so no story varies it.
  args: {
    submissionIndex: 0,
  },
  decorators: [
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
          <ModalsProvider modalProps={KOBO_MODAL_SHARED_PROPS}>
            <Box maw={250} p='md'>
              <Story />
            </Box>
          </ModalsProvider>
        </QueryClientProvider>
      )
    },
  ],
  parameters: {
    a11y: { disable: true },
  },
}

export default meta

type Story = StoryObj<typeof DataTableCell>

export const PlainText: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: simpleSurveySubmission,
    columnKey: 'First_name',
    columnValue: 'Leszek',
    question: simpleSurvey[2],
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
  parameters: {
    docs: {
      description: {
        story: 'Modal opens via Mantine modals; this story is wrapped in ModalsProvider so the expand button works.',
      },
    },
  },
}

export const SelectMultipleWithRenamedChoices: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: renamedChoicesSubmission,
    columnKey: 'Favourite_animals',
    columnValue: renamedChoicesSubmission.Favourite_animals,
    question: renamedChoicesQuestion,
    choices: renamedChoices,
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
  parameters: {
    docs: {
      description: {
        story:
          'Two of the selected choices were renamed in a newer form version, so they have no label left to show. The cell falls back to their raw values instead of dropping them, showing "a, b, Crocodile".',
      },
    },
  },
}

export const SelectMultipleAsXmlValues: Story = {
  args: {
    ...SelectMultipleWithRenamedChoices.args,
    translationIndex: -1,
  },
  parameters: {
    docs: {
      description: {
        story:
          'Same data with the "Question & choice names" table setting, which arrives here as a negative translation index. No labels are looked up, so the response shows exactly as stored: "a b c".',
      },
    },
  },
}

export const AttachmentMissing: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: missingAttachmentSubmission,
    columnKey: 'Missing_photo',
    columnValue: missingAttachmentSubmission.Missing_photo,
    question: missingAttachmentQuestion as never,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
  parameters: {
    docs: {
      description: {
        story:
          'Attachment exists in submission data but attachment payload is missing, so the cell safely falls back to raw filename text and does not open a media modal.',
      },
    },
  },
}

export const ImageAttachment: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: imageSubmission,
    columnKey: 'Photo_question',
    columnValue: imageSubmission.Photo_question,
    question: imageQuestion as never,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
}

export const AudioAttachment: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: audioSubmission,
    columnKey: 'Audio_question',
    columnValue: audioSubmission.Audio_question,
    question: audioQuestion as never,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
  // The table wraps cells in this provider, which is where the length comes from.
  decorators: [
    (Story) => (
      <AudioDurationsProvider
        assetUid={simpleSurveyAsset.uid}
        submissions={[audioSubmission]}
        visibleAudioXpaths={{ audioQuestion: ['Audio_question'], noQuestion: [] }}
      >
        <Story />
      </AudioDurationsProvider>
    ),
  ],
  parameters: {
    msw: {
      handlers: [audioDurationMockHandler],
    },
  },
  // The length shows before anything is played.
  play: async ({ canvasElement }) => {
    await expect(await within(canvasElement).findByText('00:03:52')).toBeInTheDocument()
  },
}

// The mock's permissions are random, so this grants delete. The audio row makes the confirmation say "audio recording".
const audioAssetUserCanEdit = {
  ...simpleSurveyAsset,
  effective_permissions: [{ codename: 'change_submissions' }],
  content: { ...simpleSurveyAsset.content, survey: [...simpleSurvey, audioQuestion] },
} as AssetResponse

export const AudioAttachmentDetails: Story = {
  ...AudioAttachment,
  args: { ...AudioAttachment.args, asset: audioAssetUserCanEdit },
  parameters: {
    msw: { handlers: [audioDurationMockHandler, getAssetsAttachmentsDestroyMockHandler()] },
  },
  play: async ({ canvasElement }) => {
    const page = within(document.body)
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'View details' }))
    const details = await page.findByRole('dialog', { name: 'Audio question' })

    await expect(within(details).getByRole('link', { name: 'Download' })).toHaveAttribute('href', TINY_AUDIO_DATA_URI)

    await userEvent.click(within(details).getByRole('button', { name: 'Delete' }))
    const confirm = await page.findByRole('dialog', { name: 'Delete audio recording' })
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }))

    await waitFor(() => expect(page.queryByRole('dialog')).not.toBeInTheDocument())
  },
}

export const VideoAttachment: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: videoSubmission,
    columnKey: 'Video_question',
    columnValue: videoSubmission.Video_question,
    question: videoQuestion as never,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
}

export const RenamedImageQuestion: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: renamedImageSubmission,
    columnKey: 'Photo_question_v1',
    columnValue: renamedImageSubmission.Photo_question_v1,
    question: undefined,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
  parameters: {
    docs: {
      description: {
        story:
          'The question was renamed after this submission came in, so it is gone from the form definition. The cell still shows the image, resolved from the attachment recorded in the submission.',
      },
    },
  },
}

export const RenamedAudioQuestion: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: renamedAudioSubmission,
    columnKey: 'Audio_question_v1',
    columnValue: renamedAudioSubmission.Audio_question_v1,
    question: undefined,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
  parameters: {
    docs: {
      description: {
        story:
          'Same rename, for an audio question: the player and the button that opens Single Processing both stay available, the latter pointing at the path the attachment was recorded under.',
      },
    },
  },
}

export const SupplementalTranscript: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: supplementalSubmission,
    columnKey: transcriptColumnKey,
    columnValue: undefined,
    question: undefined,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
}

export const LongSupplementalTranscript: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: longTranscriptSubmission,
    columnKey: transcriptColumnKey,
    columnValue: undefined,
    question: undefined,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
}

export const BulkProcessingInProgress: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: simpleSurveySubmissionEmpty,
    columnKey: transcriptColumnKey,
    columnValue: undefined,
    question: undefined,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
    isBulkProcessingInProgress: true,
  },
}

export const UnacceptedAutomaticTranscript: Story = {
  args: {
    asset: simpleSurveyAsset,
    submissionData: unacceptedTranscriptSubmission,
    columnKey: transcriptColumnKey,
    columnValue: undefined,
    question: undefined,
    choices: simpleSurveyChoices as unknown as [],
    showGroupName: false,
    translationIndex: 0,
    submissionCount: 2,
  },
  parameters: {
    docs: {
      description: {
        story: 'Shows a "Review" button when there is unaccepted automatic transcript content',
      },
    },
  },
}
