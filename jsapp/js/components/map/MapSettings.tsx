import { Group, Radio, Stack, Tabs, Text } from '@mantine/core'
import type { FileRejection, FileWithPath } from '@mantine/dropzone'
import { IconFileTypography } from '@tabler/icons-react'
import alertify from 'alertifyjs'
import React from 'react'
import { actions } from '#/actions'
import { getQuestionOrChoiceDisplayName, getRowName } from '#/assetUtils'
import ButtonNew from '#/components/common/ButtonNew'
import DropzoneNew from '#/components/common/DropzoneNew'
import ModalNew from '#/components/common/ModalNew'
import Select from '#/components/common/Select'
import TextInput from '#/components/common/TextInput'
import Alert from '#/components/common/alert'
import MapColorPicker from '#/components/map/MapColorPicker'
import { QUERY_LIMIT_DEFAULT, QUERY_LIMIT_OPTIONS, normalizeQueryLimit } from '#/components/map/mapUtils'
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
import { findFirstGeopoint, notify } from '#/utils'
import KoboIcon from '../common/KoboIcon'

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

interface MapSettingsState {
  activeModalTab: MapSettingsTabNames
  geoQuestions: LabelValuePair[]
  mapSettings: AssetMapStyles
  files: AssetFileResponse[]
  layerName: string
  isFileUploading: boolean
  queryCount: number
  file: FileWithPath | null
}

export default class MapSettings extends React.Component<MapSettingsProps, MapSettingsState> {
  private unlisteners: Function[] = []

  constructor(props: MapSettingsProps) {
    super(props)

    const geoQuestions: LabelValuePair[] = []
    props.asset.content?.survey?.forEach((question: any) => {
      if (isMapDisplayableGeopointType(question.type)) {
        geoQuestions.push({
          value: getRowName(question),
          label: getQuestionOrChoiceDisplayName(question, 0),
        })
      }
    })

    const queryCount = props.asset.deployment__submission_count

    const mapStyles = Object.assign({}, this.props.asset.map_styles)
    if (this.props.overridenStyles) {
      Object.assign(mapStyles, this.props.overridenStyles)
    }

    // Force first geopoint question to be selected if there otherwise would be none
    if (!mapStyles.selectedQuestion) {
      if (props.asset.content?.survey) {
        const firstGeopoint = findFirstGeopoint(props.asset.content.survey)
        // Can only fail if this component somehow does not get the survey
        if (firstGeopoint) {
          Object.assign(mapStyles, { selectedQuestion: getRowName(firstGeopoint) })
        }
      }
    }

    this.state = {
      activeModalTab: MapSettingsTabNames.colors,
      geoQuestions: geoQuestions,
      mapSettings: mapStyles,
      files: [],
      layerName: '',
      isFileUploading: false,
      queryCount: queryCount,
      file: null,
    }
  }

  componentDidMount() {
    this.unlisteners.push(actions.resources.getAssetFiles.completed.listen(this.onGetAssetFilesCompleted.bind(this)))
    actions.resources.getAssetFiles(this.props.asset.uid, ASSET_FILE_TYPES.map_layer.id)
  }

  componentWillUnmount(): void {
    this.unlisteners.forEach((unlisten) => unlisten())
  }

  // modal handling

  switchTab(newActiveTab: MapSettingsTabNames) {
    this.setState({ activeModalTab: newActiveTab })
  }

  onSave() {
    this.saveMapSettings(this.state.mapSettings)
  }

  saveMapSettings(newSettings: AssetMapStyles) {
    const assetUid = this.props.asset.uid
    if (userCan('change_asset', this.props.asset)) {
      actions.map.setMapStyles(assetUid, newSettings)
    } else {
      // pass settings to parent component directly
      // for users with no permission to edit asset
      this.props.overrideStyles(newSettings)
    }
    this.props.toggleMapSettings()
  }

  // user input handling

  onGeoPointQuestionChange(value: string) {
    this.setState((prevState) => {
      return {
        mapSettings: {
          ...prevState.mapSettings,
          selectedQuestion: value,
        },
      }
    })
  }

  onQueryLimitChange(newValue: string | null) {
    if (newValue === null) {
      return
    }
    const settings = this.state.mapSettings
    settings.querylimit = newValue
    this.setState({ mapSettings: settings })
  }

  onColorChange(newVal: ColorSetName) {
    const settings = this.state.mapSettings
    settings.colorSet = newVal
    this.setState({ mapSettings: settings })
  }

  onLayerNameChange(evt: React.ChangeEvent<HTMLInputElement>) {
    this.setState({ layerName: evt.target.value })
  }

  // handling files

  onGetAssetFilesCompleted(data: PaginatedResponse<AssetFileResponse>) {
    if (data.results) {
      this.setState({ files: data.results })
    }
  }

  uploadFile(file: FileWithPath) {
    this.setState({ isFileUploading: true })
    const description = this.state.layerName

    if (!description) {
      notify.error(t('Please add a name for your layer file.'))
      return
    }

    const metadata = {
      type: file.name.split('.').pop(),
      size: file.size,
    }
    const data = {
      content: file,
      description: description,
      file_type: 'map_layer',
      metadata: JSON.stringify(metadata),
    }
    dataInterface
      .uploadAssetFile(this.props.asset.uid, data)
      .done(() => {
        this.setState({ layerName: '', file: null, isFileUploading: false })
        actions.resources.getAssetFiles(this.props.asset.uid, 'map_layer')
      })
      .fail((error: FailResponse) => {
        this.setState({ isFileUploading: false })
        var errMsg = t('Upload error: ##error_message##.').replace('##error_message##', error.statusText)
        notify.error(errMsg)
      })
  }

  onFilesRejected(rejectedFiles: FileRejection[]) {
    if (rejectedFiles.length > 1) {
      notify.error(t('Upload error: upload only one file at a time.'))
    } else {
      rejectedFiles.forEach(() => {
        notify.error(t('Upload error: not a valid map overlay format.'))
      })
    }
  }

  deleteFile(fileUid: string) {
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
        dataInterface.deleteAssetFile(this.props.asset.uid, fileUid).done(() => {
          actions.resources.getAssetFiles(this.props.asset.uid, 'map_layer')
          dialog.destroy()
        })
      },
      oncancel: () => {
        dialog.destroy()
      },
    }
    dialog.set(opts).show()
  }

  render() {
    const queryLimit = normalizeQueryLimit(this.state.mapSettings.querylimit)
    const hasChangeAssetPermission = userCan('change_asset', this.props.asset)

    const queryLimitOptions = QUERY_LIMIT_OPTIONS.map((value) => {
      return { value: String(value), label: value.toLocaleString() }
    })

    const tabsToDisplay = buildMapSettingsTabsToDisplay({
      hasMultipleGeopointQuestions: this.state.geoQuestions.length > 1,
      hasLargeQueryCount: this.state.queryCount > QUERY_LIMIT_DEFAULT,
      hasChangeAssetPermission,
    })

    const activeTab = tabsToDisplay.includes(this.state.activeModalTab) ? this.state.activeModalTab : tabsToDisplay[0]

    return (
      <ModalNew size='lg' opened onClose={this.props.toggleMapSettings} title={t('Map Settings')}>
        <Stack>
          <Tabs value={activeTab} onChange={(value) => this.switchTab(value as MapSettingsTabNames)}>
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
                  value={this.state.mapSettings.selectedQuestion}
                  onChange={this.onGeoPointQuestionChange.bind(this)}
                >
                  <Stack>
                    {this.state.geoQuestions.map((question) => (
                      <Radio key={question.value} value={question.value} label={question.label} />
                    ))}
                  </Stack>
                </Radio.Group>
              </Tabs.Panel>
              <Tabs.Panel value={MapSettingsTabNames.overlays} pt='lg'>
                <div>
                  {this.state.files.length > 0 && (
                    <div className={'list-files'}>
                      <Text>{t('Uploaded layers')}</Text>
                      {this.state.files.map((file, i) => (
                        <div className='list-file-row' key={i}>
                          <span className='file-type'>{file.metadata.type}</span>
                          <span className='file-layer-name'>{file.description}</span>
                          <span
                            className='file-delete'
                            onClick={() => this.deleteFile(file.uid)}
                            data-tip={t('Delete layer')}
                          >
                            <i className='k-icon k-icon-trash' />
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                  <div className='layer-upload'>
                    <Text pb='md'>
                      {t(
                        'Use the form below to upload files with map data in one of these formats: CSV, KML, KMZ or GEOJSON. The data will be made available as layers for display on the map.',
                      )}
                    </Text>
                    {this.state.file ? (
                      <TextInput
                        type='text'
                        label={t('Layer name')}
                        disabled={this.state.isFileUploading}
                        placeholder={t('Layer name')}
                        value={this.state.layerName}
                        onChange={this.onLayerNameChange.bind(this)}
                      />
                    ) : (
                      <DropzoneNew
                        onDrop={([file]) => file && this.setState({ file, layerName: file.name })}
                        onReject={this.onFilesRejected.bind(this)}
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
                      <ButtonNew
                        loading={this.state.isFileUploading}
                        disabled={!this.state.file}
                        onClick={() => this.uploadFile(this.state.file!)}
                      >
                        {t('Save')}
                      </ButtonNew>
                    </Group>
                  </div>
                </div>
              </Tabs.Panel>
              <Tabs.Panel value={MapSettingsTabNames.colors} pt='lg'>
                <div className='map-settings__colors'>
                  {t('Choose the color set for the disaggregated map markers.')}
                  <MapColorPicker onChange={this.onColorChange.bind(this)} mapSettings={this.state.mapSettings} />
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
                    onChange={this.onQueryLimitChange.bind(this)}
                  />
                </div>
              </Tabs.Panel>
            </div>
          </Tabs>

          {[MapSettingsTabNames.geoquestion, MapSettingsTabNames.colors, MapSettingsTabNames.querylimit].includes(
            activeTab,
          ) && (
            <Group justify='flex-end'>
              <ButtonNew onClick={this.onSave.bind(this)}>{t('Save')}</ButtonNew>
            </Group>
          )}
        </Stack>
      </ModalNew>
    )
  }
}
