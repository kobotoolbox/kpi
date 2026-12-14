import React from 'react'

import { Group, Radio, Stack, Tabs } from '@mantine/core'
import { cloneDeep } from 'lodash-es'
import { actions } from '#/actions'
import { handleApiFail } from '#/api'
import { getRowName } from '#/assetUtils'
import ModalNew from '#/components/common/ModalNew'
import ReportsModalTabs, {
  ReportsModalTabNames,
  DEFAULT_REPORTS_MODAL_TAB,
} from '#/components/reports/reportsModalTabs.component'
import type { FailResponse, LabelValuePair } from '#/dataInterface'
import ButtonNew from '../common/ButtonNew'
import ReportColorsEditor from './reportColorsEditor.component'
import ReportTypeEditor from './reportTypeEditor.component'
import type { ReportsState } from './reports'
import type { ReportStyle, ReportStyleName } from './reportsConstants'

interface ReportStyleSettingsProps {
  parentState: ReportsState
  onClose: () => void
}

interface ReportStyleSettingsState {
  activeModalTab: ReportsModalTabNames
  reportStyle: ReportStyle
  isPending: boolean
}

/**
 * This component is being used to modify existing report style settings.
 *
 * It displays up to 4 available tabs ("type" and "color" are always available,
 * "group by" and "translation" based on the form questions).
 */
export default class ReportStyleSettings extends React.Component<ReportStyleSettingsProps, ReportStyleSettingsState> {
  private unlisteners: Function[] = []

  constructor(props: ReportStyleSettingsProps) {
    super(props)

    let initialReportStyle = props.parentState.reportStyles?.default
    if (props.parentState.currentCustomReport?.reportStyle) {
      initialReportStyle = props.parentState.currentCustomReport.reportStyle
    }

    this.state = {
      activeModalTab: DEFAULT_REPORTS_MODAL_TAB,
      reportStyle: initialReportStyle || {},
      isPending: false,
    }
  }

  componentDidMount() {
    this.unlisteners.push(
      actions.reports.setStyle.completed.listen(this.onSetStyleCompleted.bind(this)),
      actions.reports.setStyle.failed.listen(this.onSetStyleFailed.bind(this)),
      actions.reports.setCustom.completed.listen(this.onSetCustomCompleted.bind(this)),
      actions.reports.setCustom.failed.listen(this.onSetCustomFailed.bind(this)),
    )
  }

  componentWillUnmount() {
    this.unlisteners.forEach((clb) => clb())
  }

  onSetStyleCompleted() {
    this.setState({ isPending: false })
  }

  onSetStyleFailed(response: FailResponse) {
    handleApiFail(response)
    this.setState({ isPending: false })
  }

  onSetCustomCompleted() {
    this.setState({ isPending: false })
  }

  onSetCustomFailed(response: FailResponse) {
    handleApiFail(response)
    this.setState({ isPending: false })
  }

  toggleTab(tabName: ReportsModalTabNames) {
    this.setState({ activeModalTab: tabName })
  }

  onReportColorsChange(newColors: string[]) {
    const newStyle = cloneDeep(this.state.reportStyle)
    newStyle.report_colors = newColors
    this.setState({ reportStyle: newStyle })
  }

  onReportTypeChange(newType: ReportStyleName) {
    const newStyles = cloneDeep(this.state.reportStyle)
    newStyles.report_type = newType
    this.setState({ reportStyle: newStyles })
  }

  onTranslationIndexChange(newIndex: string) {
    const newStyle = cloneDeep(this.state.reportStyle)
    newStyle.translationIndex = Number.parseInt(newIndex)
    this.setState({ reportStyle: newStyle })
  }

  onGroupByChange(newValue: string) {
    const newStyle = cloneDeep(this.state.reportStyle)
    newStyle.groupDataBy = newValue
    this.setState({ reportStyle: newStyle })
  }

  saveReportStyles() {
    const currentCustomReport = this.props.parentState.currentCustomReport
    const assetUid = this.props.parentState.asset?.uid

    if (!assetUid) {
      return
    }

    if (currentCustomReport) {
      const reportCustom = cloneDeep(this.props.parentState.asset?.report_custom || {})
      if (reportCustom) {
        reportCustom[currentCustomReport.crid].reportStyle = this.state.reportStyle
        actions.reports.setCustom(assetUid, reportCustom, currentCustomReport.crid)
        this.setState({ isPending: true })
      }
    } else {
      const parentReportStyles = this.props.parentState.reportStyles
      if (parentReportStyles?.default) {
        Object.assign(parentReportStyles.default, this.state.reportStyle)
        actions.reports.setStyle(assetUid, parentReportStyles)
        this.setState({ isPending: true })
      }
    }
  }

  render() {
    const rows = this.props.parentState.rowsByIdentifier || {}
    const translations = this.props.parentState.asset?.content?.translations || []
    const reportStyle = this.state.reportStyle

    const groupByOptions = []
    groupByOptions.push({
      value: '',
      label: t('No grouping'),
    })

    for (const key in rows) {
      if (key in rows && 'type' in rows[key] && rows[key].type === 'select_one') {
        const row = rows[key]
        const val = row.name || row.$autoname
        let label: string = row.label?.[0] || ''
        if (
          translations.length > 1 &&
          typeof reportStyle.translationIndex === 'number' &&
          row.label?.[reportStyle.translationIndex]
        ) {
          label = row.label?.[reportStyle.translationIndex] || getRowName(row)
        }

        // Safeguard for TS reasons
        if (val !== undefined) {
          groupByOptions.push({
            value: val,
            label: label,
          })
        }
      }
    }

    const tabs: ReportsModalTabNames[] = [ReportsModalTabNames['chart-type'], ReportsModalTabNames.colors]

    if (groupByOptions.length > 1) {
      tabs.push(ReportsModalTabNames['group-by'])
    }

    const selectedTranslationOptions: LabelValuePair[] = []
    if (translations.length > 1) {
      tabs.push(ReportsModalTabNames.translation)
      translations?.map((row, i) => {
        selectedTranslationOptions.push({
          value: String(i),
          label: row || t('Unnamed language'),
        })
      })
    }

    return (
      <ModalNew opened size='lg' title={t('Edit Report Style')} onClose={this.props.onClose}>
        <Tabs value={this.state.activeModalTab}>
          <Tabs.List>
            <ReportsModalTabs
              tabs={tabs}
              activeTabName={this.state.activeModalTab}
              onRequestTabChange={this.toggleTab.bind(this)}
            />
          </Tabs.List>
          <Tabs.Panel pt='xl' value={ReportsModalTabNames['chart-type']}>
            <ReportTypeEditor style={reportStyle} onChange={this.onReportTypeChange.bind(this)} />
          </Tabs.Panel>
          <Tabs.Panel pt='xl' value={ReportsModalTabNames.colors}>
            <ReportColorsEditor style={reportStyle} onChange={this.onReportColorsChange.bind(this)} />
          </Tabs.Panel>
          <Tabs.Panel value={ReportsModalTabNames['group-by']}>
            <Radio.Group pt='xl' value={reportStyle.groupDataBy || ''} onChange={this.onGroupByChange.bind(this)}>
              <Stack>
                {groupByOptions.map((option) => (
                  <Radio label={option.label} key={option.value} value={option.value} name='reports-groupby' />
                ))}
              </Stack>
            </Radio.Group>
          </Tabs.Panel>
          <Tabs.Panel pt='xl' value={ReportsModalTabNames.translation}>
            <Radio.Group
              value={String(reportStyle.translationIndex)}
              onChange={this.onTranslationIndexChange.bind(this)}
            >
              <Stack>
                {selectedTranslationOptions.map((option) => (
                  <Radio
                    label={option.label}
                    key={option.value}
                    value={option.value}
                    name='reports-selected-translation'
                  />
                ))}
              </Stack>
            </Radio.Group>
          </Tabs.Panel>
        </Tabs>
        <Group pt='xl' justify='flex-end'>
          <ButtonNew
            variant='filled'
            size='lg'
            onClick={this.saveReportStyles.bind(this)}
            loading={this.state.isPending}
          >
            {t('Save')}
          </ButtonNew>
        </Group>
      </ModalNew>
    )
  }
}
