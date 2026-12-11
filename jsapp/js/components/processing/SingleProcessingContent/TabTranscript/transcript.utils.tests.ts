import type { DataSupplementResponse } from '#/api/models/dataSupplementResponse'
import { getEstimatedTranscriptionDurationSeconds } from '#/utils'
import { MAX_AUTOMATIC_TRANSCRIPTION_AUDIO_MINUTES } from '../../common/constants'
import { buildAutomaticTranscriptSupplement, buildAutomaticTranscriptVersion } from './transcript.mocks'
import {
  getTranscriptionProgress,
  isAudioTooLongForAutomaticTranscription,
  secondsToTranscriptionEstimate,
} from './transcript.utils'

// Both stores send a request on import. It fails in jsdom soon after and breaks the suite if a test is still running.
jest.mock('#/envStore', () => ({ __esModule: true, default: { data: {} } }))
jest.mock('#/stores/profile', () => ({ __esModule: true, default: {} }))

const XPATH = 'audio_question'
// Transcribing these is estimated at 53 s and 449 s.
const TEN_MINUTES = 600
const TWO_HOURS = 7200
const LIMIT_SECONDS = MAX_AUTOMATIC_TRANSCRIPTION_AUDIO_MINUTES * 60

describe('secondsToTranscriptionEstimate', () => {
  const cases = [
    { audioSeconds: 0, estimateSeconds: 17, wording: 'about a minute' },
    { audioSeconds: TEN_MINUTES, estimateSeconds: 53, wording: 'about a minute' },
    { audioSeconds: 767, estimateSeconds: 63, wording: 'about 2 minutes' },
    { audioSeconds: TWO_HOURS, estimateSeconds: 449, wording: 'about 8 minutes' },
  ]

  for (const { audioSeconds, estimateSeconds, wording } of cases) {
    it(`rounds a ${estimateSeconds} s estimate up to "${wording}"`, () => {
      chai.expect(getEstimatedTranscriptionDurationSeconds(audioSeconds)).to.equal(estimateSeconds)
      chai.expect(secondsToTranscriptionEstimate(audioSeconds)).to.equal(wording)
    })
  }
})

describe('getTranscriptionProgress', () => {
  const started = buildAutomaticTranscriptVersion('2026-01-01T10:00:00Z')
  const supplement = buildAutomaticTranscriptSupplement(XPATH, [started])
  const at = (time: string) => Date.parse(`2026-01-01T${time}Z`)

  it('counts from the version start to now', () => {
    chai.expect(getTranscriptionProgress(supplement, XPATH, TEN_MINUTES, at('10:00:30'))).to.deep.equal({
      percent: 56,
      isOverdue: false,
    })
    chai.expect(getTranscriptionProgress(supplement, XPATH, TWO_HOURS, at('10:05:00'))).to.deep.equal({
      percent: 66,
      isOverdue: false,
    })
    // The action's `_dateModified` stays at 10:00:00 here, as with a stalled worker.
    chai.expect(getTranscriptionProgress(supplement, XPATH, TWO_HOURS, at('10:08:00'))).to.deep.equal({
      percent: 99,
      isOverdue: true,
    })
  })

  it('never reaches 100% at exactly the estimate', () => {
    chai.expect(getTranscriptionProgress(supplement, XPATH, TEN_MINUTES, at('10:00:53'))).to.deep.equal({
      percent: 99,
      isOverdue: false,
    })
  })

  it('counts from the latest version, not the action or older versions', () => {
    const older = buildAutomaticTranscriptVersion('2026-01-01T09:00:00Z', 'complete')
    const withHistory = buildAutomaticTranscriptSupplement(XPATH, [older, started], '2026-01-01T08:00:00Z')
    chai.expect(getTranscriptionProgress(withHistory, XPATH, TEN_MINUTES, at('10:00:30'))?.percent).to.equal(56)
  })

  it('works on the optimistic update of a first transcript, which has no action dates yet', () => {
    // Missing `_dateCreated` and `_dateModified` on purpose, like the cache before the PATCH returns.
    const optimistic = {
      _version: '1',
      [XPATH]: { automatic_google_transcription: { _versions: [started] } },
    } as unknown as DataSupplementResponse
    chai
      .expect(getTranscriptionProgress(optimistic, XPATH, TEN_MINUTES, at('10:00:30')))
      .to.deep.equal({ percent: 56, isOverdue: false })
  })

  it('returns undefined without an automatic transcript', () => {
    chai.expect(
      getTranscriptionProgress({ _version: '1' } as DataSupplementResponse, XPATH, TEN_MINUTES, at('10:00:30')),
    ).to.be.undefined
  })
})

describe('isAudioTooLongForAutomaticTranscription', () => {
  it('passes audio shorter than the limit', () => {
    chai.expect(isAudioTooLongForAutomaticTranscription(LIMIT_SECONDS - 1)).to.equal(false)
  })

  it('passes audio exactly at the limit', () => {
    chai.expect(isAudioTooLongForAutomaticTranscription(LIMIT_SECONDS)).to.equal(false)
  })

  it('rejects audio over the limit', () => {
    chai.expect(isAudioTooLongForAutomaticTranscription(LIMIT_SECONDS + 1)).to.equal(true)
    chai.expect(isAudioTooLongForAutomaticTranscription(60 * 61)).to.equal(true)
  })

  it('passes a length of zero, so an audio we could not measure does not block anyone', () => {
    chai.expect(isAudioTooLongForAutomaticTranscription(0)).to.equal(false)
  })
})
