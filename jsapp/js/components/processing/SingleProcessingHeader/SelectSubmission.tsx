import { Loader } from '@mantine/core'
import cx from 'classnames'
import React from 'react'
import { isExactCount } from '#/api/limitedCount'
import type { DataResponse } from '#/api/models/dataResponse'
import {
  type assetsDataListResponse,
  getAssetsDataListQueryKey,
  useAssetsDataList,
} from '#/api/react-query/survey-data'
import Button from '#/components/common/button'
import { getActiveLanguageCode, getActiveTab, goToProcessing } from '#/components/processing/routes.utils'
import protectorHelpers from '#/protector/protectorHelpers'
import { getSubmissionRootUuid } from '#/utils'
import styles from './index.module.scss'

const selectNeighborResults = (data: assetsDataListResponse) => {
  if (data.status !== 200) return
  if (!data.data.results.length) return
  return {
    submission: data.data.results[0],
    count: data.data.count,
  }
}

interface Props {
  submission?: DataResponse
  assetUid: string
  xpath: string
  hasUnsavedWork: boolean
}

/**
 * Component with the current question label and the UI for switching between
 * submissions and questions. It also has means of leaving Single Processing
 * via "DONE" button.
 */
export default function SelectSubmission({ assetUid, submission, xpath, hasUnsavedWork }: Props) {
  if (!submission) return

  // Because submission times are only accurate to the second,_id
  // is the only easy way to figure out where a submission is on
  // an intuitively ordered list of submissions. If we decide to stop using
  // _id, we will need to consult with backend team for other solutions
  function getNeighborParams(id: number, direction: 'next' | 'prev') {
    const isNext = direction === 'next' // Next = Older (Down)
    const op = isNext ? '$lt' : '$gt'
    const sortDir = isNext ? -1 : 1

    return {
      limit: 1,
      start: 0,
      query: JSON.stringify({
        _id: { [op]: id },
      }),
      sort: JSON.stringify({ _id: sortDir }),
    }
  }

  const nextParams = getNeighborParams(submission._id, 'next')
  const queryNext = useAssetsDataList(assetUid, nextParams, {
    query: {
      queryKey: getAssetsDataListQueryKey(assetUid, nextParams),
      enabled: !!assetUid,
      select: selectNeighborResults,
    },
  })

  const prevParams = getNeighborParams(submission._id, 'prev')
  const queryPrev = useAssetsDataList(assetUid, prevParams, {
    query: {
      queryKey: getAssetsDataListQueryKey(assetUid, prevParams),
      enabled: !!assetUid,
      select: selectNeighborResults,
    },
  })

  // No data means no neighbor on that side. Counts can be 'many' or 'unknown'
  // past the server's cap, in which case we can't tell the position.
  const prevCount = queryPrev.data?.count ?? 0
  const nextCount = queryNext.data?.count ?? 0
  const hasExactCounts = isExactCount(prevCount) && isExactCount(nextCount)

  const goPrev = () => {
    if (!queryPrev.data) return
    protectorHelpers.safeExecute(hasUnsavedWork, () =>
      goToProcessing(
        assetUid,
        xpath,
        getSubmissionRootUuid(queryPrev.data!.submission),
        getActiveTab(),
        getActiveLanguageCode(),
      ),
    )
  }

  const goNext = () => {
    if (!queryNext.data) return
    protectorHelpers.safeExecute(hasUnsavedWork, () =>
      goToProcessing(
        assetUid,
        xpath,
        getSubmissionRootUuid(queryNext.data!.submission),
        getActiveTab(),
        getActiveLanguageCode(),
      ),
    )
  }

  const isLoading = queryPrev.isPending || queryNext.isPending

  return (
    <section className={styles.column}>
      <nav className={styles.submissions}>
        {/* Always rendered so the space stays reserved when the count can't be shown */}
        <div className={styles.countContainer}>
          {!isLoading && hasExactCounts && (
            <div className={styles.count}>
              <strong>
                {t('Item')}
                &nbsp;
                {prevCount + 1}
              </strong>
              &nbsp;
              {t('of ##total_count##').replace('##total_count##', String(prevCount + nextCount + 1))}
            </div>
          )}
        </div>

        <div className={cx(styles.navButtons, { [styles.navButtonsLoading]: isLoading })}>
          {isLoading && <Loader size='sm' className={styles.navButtonsLoader} />}

          <Button
            type='text'
            size='s'
            startIcon='arrow-up'
            onClick={goPrev}
            isDisabled={!queryPrev.data?.submission || isLoading}
          />

          <Button
            type='text'
            size='s'
            endIcon='arrow-down'
            onClick={goNext}
            isDisabled={!queryNext.data?.submission || isLoading}
          />
        </div>
      </nav>
    </section>
  )
}
