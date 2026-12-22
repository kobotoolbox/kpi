import React, { useEffect, useState } from 'react'
import DocumentTitle from 'react-document-title'
import bem from '#/bem'
import AnonymousExports from '#/components/projectDownloads/AnonymousExports'
import LegacyExports from '#/components/projectDownloads/LegacyExports'
import ProjectExportsCreator from '#/components/projectDownloads/ProjectExportsCreator'
import ProjectExportsList from '#/components/projectDownloads/ProjectExportsList'
import SynchronousExportsTable from '#/components/projectDownloads/SynchronousExportsTable'
import { DEFAULT_EXPORT_SETTINGS } from '#/components/projectDownloads/exportsConstants'
import type { AssetResponse } from '#/dataInterface'
import profileStore from '#/stores/profile'
import type { ExportTypeDefinition } from './exportsConstants'

interface ProjectDownloadsProps {
  asset: AssetResponse
}

/**
 * This is the ROUTES.FORM_DOWNLOADS route component. It will check whether the
 * user is logged in or not and display proper child components.
 *
 * @prop {object} asset
 */
export default function ProjectDownloads(props: ProjectDownloadsProps) {
  const [selectedExportType, setSelectedExportType] = useState<ExportTypeDefinition>(
    DEFAULT_EXPORT_SETTINGS.EXPORT_TYPE,
  )
  // True once the type was chosen by the user or by saved settings, so a later
  // settings load must not override it
  const [shouldKeepExportType, setShouldKeepExportType] = useState(false)

  useEffect(() => {
    setShouldKeepExportType(false)
    setSelectedExportType(DEFAULT_EXPORT_SETTINGS.EXPORT_TYPE)
  }, [props.asset.uid])

  function onSetSelectedExportType(newType: ExportTypeDefinition) {
    setSelectedExportType(newType)
    setShouldKeepExportType(true)
  }

  function renderLoggedInExports() {
    if (selectedExportType.isLegacy) {
      return (
        <LegacyExports
          asset={props.asset}
          selectedExportType={selectedExportType}
          setSelectedExportType={onSetSelectedExportType}
        />
      )
    }

    return (
      <React.Fragment>
        <ProjectExportsCreator
          asset={props.asset}
          onLastSettingsApplied={() => setShouldKeepExportType(true)}
          selectedExportType={selectedExportType}
          setSelectedExportType={onSetSelectedExportType}
          shouldKeepExportType={shouldKeepExportType}
        />
        <ProjectExportsList asset={props.asset} selectedExportType={selectedExportType} />
        <SynchronousExportsTable assetUid={props.asset.uid} />
      </React.Fragment>
    )
  }

  const docTitle = props.asset.name || t('Untitled')

  return (
    <DocumentTitle title={`${docTitle} | ${t('Data')} | ${t('Downloads')} | KoboToolbox`}>
      <bem.FormView className='project-downloads'>
        <bem.FormView__row>
          <bem.FormView__cell m={['page-title']}>{t('Downloads')}</bem.FormView__cell>

          {profileStore.isLoggedIn && renderLoggedInExports()}

          {!profileStore.isLoggedIn && (
            <AnonymousExports
              asset={props.asset}
              selectedExportType={selectedExportType}
              setSelectedExportType={onSetSelectedExportType}
            />
          )}
        </bem.FormView__row>
      </bem.FormView>
    </DocumentTitle>
  )
}
