import { Box, Stack } from '@mantine/core'
import React from 'react'
import DocumentTitle from 'react-document-title'
import { useParams } from 'react-router-dom'
import { useAssetQuery } from '#/api/useAssetQuery'
import LoadingSpinner from '#/components/common/loadingSpinner'
import LimitNotifications from '#/components/usageLimits/limitNotifications.component'
import SubmissionsCountGraph from '#/project/submissionsCountGraph.component'
import styles from './FormSummary.module.scss'
import FormSummaryProjectInfo from './FormSummaryProjectInfo'
import ProjectDataNav from './ProjectDataNav'
import ProjectLinksNav from './ProjectLinksNav'
import ProjectTeam from './ProjectTeam'
import SummarySection from './SummarySection'

/** The project summary page. */
export default function FormSummary() {
  const assetQuery = useAssetQuery(useParams().uid)
  const asset = assetQuery.data

  return (
    <DocumentTitle title={`${asset?.name || t('Untitled')} | ${t('Summary')} | KoboToolbox`}>
      <Box className={styles.root}>
        <LimitNotifications />

        {assetQuery.isPending && <LoadingSpinner />}

        {asset && (
          <Box className={styles.columns}>
            <Stack gap={40} className={styles.mainColumn}>
              <FormSummaryProjectInfo asset={asset} />

              <SummarySection title={t('Submissions')}>
                <SubmissionsCountGraph assetUid={asset.uid} />
              </SummarySection>
            </Stack>

            <Stack gap={40} className={styles.sideColumn}>
              <ProjectLinksNav asset={asset} />
              <ProjectDataNav asset={asset} />
              <ProjectTeam asset={asset} />
            </Stack>
          </Box>
        )}
      </Box>
    </DocumentTitle>
  )
}
