import { Group, Radio, Stack, Tabs, Text } from '@mantine/core'
import type { FileRejection, FileWithPath } from '@mantine/dropzone'
import { IconFileTypography } from '@tabler/icons-react'
import alertify from 'alertifyjs'
import React, { useEffect, useMemo, useState } from 'react'
import { actions } from '#/actions'
import { getQuestionOrChoiceDisplayName, getRowName } from '#/assetUtils'
import ButtonNew from '#/components/common/ButtonNew'
import DropzoneNew from '#/components/common/DropzoneNew'
import KoboIcon from '#/components/common/KoboIcon'
import Modal from '#/components/common/Modal'
import Select from '#/components/common/Select'
import TextInput from '#/components/common/TextInput'
import Alert from '#/components/common/alert'
import MapColorPicker from '#/components/map/MapColorPicker'
import { QUERY_LIMIT_DEFAULT, QUERY_LIMIT_OPTIONS, normalizeQueryLimit } from '#/components/map/mapUtils'
import { getOverlayFileType, parseOverlayFile } from '#/components/map/parseOverlayFile'
import { userCan } from '#/components/permissions/utils'
import { ASSET_FILE_TYPES, isMapDisplayableGeopointType } from '#/constants'
import { dataInterface } from '#/dataInterface'
import type {
  AssetFileResponse,
  AssetMapStyles,
  AssetResponse,
  ColorSetName,
  FailResponse,
  LabelValuePair,
  PaginatedResponse,
} from '#/dataInterface'
import { findFirstGeopoint } from '#/utils'

enum MapSettingsTabNames {
  colors = 'colors',
  querylimit = 'querylimit',
  geoquestion = 'geoquestion',
  overlays = 'overlays',
}

export interface MapSettingsTabsConditions {
  hasMultipleGeopointQuestions: boolean
  hasLargeQueryCount: boolean
  hasChangeAssetPermission: boolean
}

export function buildMapSettingsTabsToDisplay({
  hasMultipleGeopointQuestions,
  hasLargeQueryCount,
  hasChangeAssetPermission,
}: MapSettingsTabsConditions): MapSettingsTabNames[] {
  const enabledTabs = new Set<MapSettingsTabNames>([MapSettingsTabNames.colors])

  if (hasChangeAssetPermission) {
    enabledTabs.add(MapSettingsTabNames.overlays)
  }

  if (hasMultipleGeopointQuestions) {
    enabledTabs.add(MapSettingsTabNames.geoquestion)
  }
  if (hasLargeQueryCount) {
    enabledTabs.add(MapSettingsTabNames.querylimit)
  }

  return Array.from(TABS.keys()).filter((tabId) => enabledTabs.has(tabId))
}

interface MapSettingsTabDefinition {
  id: MapSettingsTabNames
  label: string
}

const MAP_LAYER_DROPZONE_ACCEPT = {
  'text/csv': ['.csv'],
  'application/vnd.google-earth.kml+xml': ['.kml'],
  'application/vnd.google-earth.kmz': ['.kmz'],
  'application/json': ['.geojson', '.json'],
  'application/geo+json': ['.geojson'],
}

// FYI the order here matters and influences the order of tabs in UI
const TABS = new Map<MapSettingsTabNames, MapSettingsTabDefinition>([
  [MapSettingsTabNames.colors, { id: MapSettingsTabNames.colors, label: t('Marker Colors') }],
  [MapSettingsTabNames.querylimit, { id: MapSettingsTabNames.querylimit, label: t('Query Limit') }],
  [MapSettingsTabNames.geoquestion, { id: MapSettingsTabNames.geoquestion, label: t('Geopoint Question') }],
  [MapSettingsTabNames.overlays, { id: MapSettingsTabNames.overlays, label: t('Overlays') }],
])

interface MapSettingsProps {
  asset: AssetResponse
  toggleMapSettings: () => void
  overrideStyles: (mapStyles: AssetMapStyles) => void
  overridenStyles?: AssetMapStyles
}

const MapSettings = ({ asset, toggleMapSettings, overrideStyles, overridenStyles }: MapSettingsProps) => {
  const [activeModalTab, setActiveModalTab] = useState<MapSettingsTabNames>(MapSettingsTabNames.colors)
  const [pendingFile, setPendingFile] = useState<FileWithPath | null>(null)
  const [layerName, setLayerName] = useState<string>('')
  const [isFileValidating, setIsFileValidating] = useState<boolean>(false)
  const [isFileUploading, setIsFileUploading] = useState<boolean>(false)
  const [files, setFiles] = useState<AssetFileResponse[]>([])
  const [importError, setImportError] = useState<string | null>(null)
  const [mapSettings, setMapSettings] = useState<AssetMapStyles>(() => {
    const styles = { ...asset.map_styles, ...overridenStyles }

    // Force first geopoint question to be selected if there otherwise would be none
    if (!styles.selectedQuestion && asset.content?.survey) {
      const firstGeopoint = findFirstGeopoint(asset.content.survey)
      // Can only fail if this component somehow does not get the survey
      if (firstGeopoint) {
        styles.selectedQuestion = getRowName(firstGeopoint)
      }
    }

    return styles
  })

  const geoQuestions = useMemo<LabelValuePair[]>(
    () =>
      (asset.content?.survey ?? [])
        .filter((question) => isMapDisplayableGeopointType(question.type))
        .map((question) => {
          return {
            value: getRowName(question),
            label: getQuestionOrChoiceDisplayName(question, 0),
          }
        }),
    [asset.content?.survey],
  )

  const queryCount = asset.deployment__submission_count

  useEffect(() => {
    const unlisten = actions.resources.getAssetFiles.completed.listen((data: PaginatedResponse<AssetFileResponse>) => {
      if (data.results) {
        setFiles(data.results)
      }
    })
    actions.resources.getAssetFiles(asset.uid, ASSET_FILE_TYPES.map_layer.id)

    return () => unlisten()
  }, [asset.uid])

  const saveMapSettings = (newSettings: AssetMapStyles) => {
    const assetUid = asset.uid
    if (userCan('change_asset', asset)) {
      actions.map.setMapStyles(assetUid, newSettings)
    } else {
      // pass settings to parent component directly
      // for users with no permission to edit asset
      overrideStyles(newSettings)
    }
    toggleMapSettings()
  }

  // user input handling

  const onGeoPointQuestionChange = (value: string) => {
    setMapSettings((prevState) => {
      return {
        ...prevState,
        selectedQuestion: value,
      }
    })
  }

  const onQueryLimitChange = (newValue: string | null) => {
    if (newValue === null) {
      return
    }
    setMapSettings((prevState) => {
      return {
        ...prevState,
        querylimit: newValue,
      }
    })
  }

  const onColorChange = (newVal: ColorSetName) => {
    setMapSettings((prevState) => {
      return {
        ...prevState,
        colorSet: newVal,
      }
    })
  }

  const onLayerNameChange = (evt: React.ChangeEvent<HTMLInputElement>) => {
    setLayerName(evt.target.value)
  }

  // handling files

  const uploadFile = (file: FileWithPath) => {
    setIsFileUploading(true)
    const description = layerName

    const metadata = {
      type: getOverlayFileType(file.name),
      size: file.size,
    }
    const data = {
      content: file,
      description,
      file_type: 'map_layer',
      metadata: JSON.stringify(metadata),
    }
    dataInterface
      .uploadAssetFile(asset.uid, data)
      .done(() => {
        setLayerName('')
        setPendingFile(null)
        setIsFileUploading(false)
        setImportError(null)
        actions.resources.getAssetFiles(asset.uid, 'map_layer')
      })
      .fail((error: FailResponse) => {
        setIsFileUploading(false)
        var errMsg = t('Upload error: ##error_message##.').replace('##error_message##', error.statusText)
        setImportError(errMsg)
      })
  }

  const onFileDropped = async (file: FileWithPath) => {
    setIsFileValidating(true)
    try {
      setImportError(null)
      await parseOverlayFile(file, getOverlayFileType(file.name))
    } catch (err) {
      console.error(err)
      const detail = err instanceof Error ? err.message : ''
      setImportError(t('Upload error: ##error_message##.').replace('##error_message##', detail))
      return
    } finally {
      setIsFileValidating(false)
    }
    setPendingFile(file)
    setLayerName(file.name)
  }

  const onFilesRejected = (rejectedFiles: FileRejection[]) => {
    if (rejectedFiles.length > 1) {
      setImportError(t('Upload error: upload only one file at a time.'))
    } else {
      rejectedFiles.forEach(() => {
        setImportError(t('Upload error: not a valid map overlay format.'))
      })
    }
  }

  const deleteFile = (fileUid: string) => {
    const dialog = alertify.dialog('confirm')

    const message =
      t('Are you sure you want to delete this file?') +
      '<br/><br/><strong>' +
      t('This action cannot be undone.') +
      '</strong>'

    const opts = {
      title: t('Delete File'),
      message: message,
      labels: { ok: t('Delete'), cancel: t('Cancel') },
      onok: () => {
        dataInterface.deleteAssetFile(asset.uid, fileUid).done(() => {
          actions.resources.getAssetFiles(asset.uid, 'map_layer')
          dialog.destroy()
        })
      },
      oncancel: () => {
        dialog.destroy()
      },
    }
    dialog.set(opts).show()
  }

  const queryLimit = normalizeQueryLimit(mapSettings.querylimit)
  const hasChangeAssetPermission = userCan('change_asset', asset)

  const queryLimitOptions = QUERY_LIMIT_OPTIONS.map((value) => {
    return { value: String(value), label: value.toLocaleString() }
  })

  const tabsToDisplay = buildMapSettingsTabsToDisplay({
    hasMultipleGeopointQuestions: geoQuestions.length > 1,
    hasLargeQueryCount: queryCount > QUERY_LIMIT_DEFAULT,
    hasChangeAssetPermission,
  })

  const activeTab = tabsToDisplay.includes(activeModalTab) ? activeModalTab : tabsToDisplay[0]

  return (
    <Modal size='lg' opened onClose={toggleMapSettings} title={t('Map Settings')}>
      <Stack>
        <Tabs value={activeTab} onChange={(value) => setActiveModalTab(value as MapSettingsTabNames)}>
          <Tabs.List>
            {tabsToDisplay.map((tabId) => (
              <Tabs.Tab key={tabId} value={tabId}>
                {TABS.get(tabId)?.label}
              </Tabs.Tab>
            ))}
          </Tabs.List>

          <div className='tabs-content map-settings'>
            <Tabs.Panel value={MapSettingsTabNames.geoquestion} pt='lg'>
              <Radio.Group
                label={t('Choose the Geopoint question you would like to display on the map:')}
                value={mapSettings.selectedQuestion}
                onChange={onGeoPointQuestionChange}
              >
                <Stack>
                  {geoQuestions.map((question) => (
                    <Radio key={question.value} value={question.value} label={question.label} />
                  ))}
                </Stack>
              </Radio.Group>
            </Tabs.Panel>
            <Tabs.Panel value={MapSettingsTabNames.overlays} pt='lg'>
              <div>
                {files.length > 0 && (
                  <div className={'list-files'}>
                    <Text>{t('Uploaded layers')}</Text>
                    {files.map((file, i) => (
                      <div className='list-file-row' key={i}>
                        <span className='file-type'>{file.metadata.type}</span>
                        <span className='file-layer-name'>{file.description}</span>
                        <span className='file-delete' onClick={() => deleteFile(file.uid)} data-tip={t('Delete layer')}>
                          <i className='k-icon k-icon-trash' />
                        </span>
                      </div>
                    ))}
                  </div>
                )}
                <Text pb='md'>
                  {t(
                    'Use the form below to upload files with map data in one of these formats: CSV, KML, KMZ or GEOJSON. The data will be made available as layers for display on the map.',
                  )}
                </Text>
                {importError && (
                  <Alert iconName='alert' type='error' mb='md'>
                    {importError}
                  </Alert>
                )}
                {pendingFile ? (
                  <TextInput
                    type='text'
                    label={t('Layer name')}
                    disabled={isFileUploading}
                    placeholder={t('Layer name')}
                    value={layerName}
                    onChange={onLayerNameChange}
                  />
                ) : (
                  <DropzoneNew
                    loading={isFileValidating}
                    onDrop={([file]) => {
                      if (file) {
                        onFileDropped(file)
                      }
                    }}
                    onReject={onFilesRejected}
                    multiple={false}
                    accept={MAP_LAYER_DROPZONE_ACCEPT}
                  >
                    <Stack gap='xs' align='center' style={{ pointerEvents: 'none' }}>
                      <KoboIcon icon={IconFileTypography} size={52} />
                      <Text ta='center' fw={500}>
                        {t('Drag and drop the map data file here or click to browse')}
                      </Text>
                    </Stack>
                  </DropzoneNew>
                )}
                <Group pt='md' justify='flex-end'>
                  {pendingFile && (
                    <ButtonNew disabled={isFileUploading} variant='light' onClick={() => setPendingFile(null)}>
                      {t('Back')}
                    </ButtonNew>
                  )}
                  <ButtonNew
                    loading={isFileUploading}
                    disabled={!pendingFile || !layerName}
                    onClick={() => uploadFile(pendingFile!)}
                  >
                    {t('Save')}
                  </ButtonNew>
                </Group>
              </div>
            </Tabs.Panel>
            <Tabs.Panel value={MapSettingsTabNames.colors} pt='lg'>
              <div className='map-settings__colors'>
                {t('Choose the color set for the disaggregated map markers.')}
                <MapColorPicker onChange={onColorChange} mapSettings={mapSettings} />
              </div>
            </Tabs.Panel>
            <Tabs.Panel value={MapSettingsTabNames.querylimit} pt='lg'>
              <div>
                {t(
                  'By default the map is limited to the ##QUERY_LIMIT_DEFAULT## most recent submissions. You can increase this limit to a different value.',
                ).replace('##QUERY_LIMIT_DEFAULT##', QUERY_LIMIT_DEFAULT.toLocaleString())}
                <Alert type='warning' iconName='warning' className='change-limit-warning'>
                  {t('Warning: Displaying a large number of points can take a long time to load')}
                </Alert>
                <Select
                  size='md'
                  label={t('Maximum number of submissions')}
                  searchable={false}
                  clearable={false}
                  allowDeselect={false}
                  data={queryLimitOptions}
                  value={String(queryLimit)}
                  onChange={onQueryLimitChange}
                />
              </div>
            </Tabs.Panel>
          </div>
        </Tabs>

        {[MapSettingsTabNames.geoquestion, MapSettingsTabNames.colors, MapSettingsTabNames.querylimit].includes(
          activeTab,
        ) && (
          <Group justify='flex-end'>
            <ButtonNew onClick={() => saveMapSettings(mapSettings)}>{t('Save')}</ButtonNew>
          </Group>
        )}
      </Stack>
    </Modal>
  )
}

export default MapSettings
