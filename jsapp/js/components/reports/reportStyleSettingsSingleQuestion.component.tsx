import React from 'react'

import { Center, Group, Stack, Tabs } from '@mantine/core'
import { cloneDeep } from 'lodash-es'
import { actions } from '#/actions'
import { handleApiFail } from '#/api'
import ModalNew from '#/components/common/ModalNew'
import ReportsModalTabs, {
  ReportsModalTabNames,
  DEFAULT_REPORTS_MODAL_TAB,
} from '#/components/reports/reportsModalTabs.component'
import type { FailResponse } from '#/dataInterface'
import { recordKeys } from '#/utils'
import ButtonNew from '../common/ButtonNew'
import ReportColorsEditor from './reportColorsEditor.component'
import ReportTypeEditor from './reportTypeEditor.component'
import type { ReportsState } from './reports'
import type { ReportStyle, ReportStyleName } from './reportsConstants'

interface ReportStyleSettingsSingleQuestionProps {
  parentState: ReportsState
  question: string
  onClose: () => void
}

interface ReportStyleSettingsSingleQuestionState {
  activeModalTab: ReportsModalTabNames
  reportStyle: ReportStyle
  isPending: boolean
}

/**
 * This is a component that is being used for editing report styles for a single
 * question. So basically for overriding the main report settings.
 *
 * It displays 2 available tabs ("type" and "color").
 */
export default class ReportStyleSettingsSingleQuestion extends React.Component<
  ReportStyleSettingsSingleQuestionProps,
  ReportStyleSettingsSingleQuestionState
> {
  private unlisteners: Function[] = []

  constructor(props: ReportStyleSettingsSingleQuestionProps) {
    super(props)

    this.state = {
      activeModalTab: DEFAULT_REPORTS_MODAL_TAB,
      reportStyle: {},
      isPending: false,
    }
  }

  toggleTab(tabName: ReportsModalTabNames) {
    this.setState({ activeModalTab: tabName })
  }

  componentDidMount() {
    this.unlisteners.push(
      actions.reports.setStyle.completed.listen(this.onSetStyleCompleted.bind(this)),
      actions.reports.setStyle.failed.listen(this.onSetStyleFailed.bind(this)),
      actions.reports.setCustom.completed.listen(this.onSetCustomCompleted.bind(this)),
      actions.reports.setCustom.failed.listen(this.onSetCustomFailed.bind(this)),
    )

    let specificSettings: { [rowName: string]: ReportStyle } | undefined

    if (this.props.parentState.currentCustomReport) {
      specificSettings = this.props.parentState.currentCustomReport.specified
    } else {
      specificSettings = this.props.parentState.reportStyles?.specified
    }

    if (
      specificSettings &&
      this.props.question in specificSettings &&
      specificSettings?.[this.props.question] &&
      recordKeys(specificSettings[this.props.question]).length
    ) {
      const reportStyle = Object.assign({}, specificSettings[this.props.question])
      this.setState({ reportStyle: reportStyle })
    }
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

  saveSettings(reset: boolean) {
    const assetUid = this.props.parentState.asset?.uid
    const customReport = this.props.parentState.currentCustomReport

    if (!assetUid) {
      return
    }

    if (customReport) {
      // TODO FIXME: we are mutating parent state data here (we shouldn't!)
      const parentReportCustom = this.props.parentState.asset?.report_custom

      if (parentReportCustom) {
        const newStyle = reset ? {} : this.state.reportStyle

        const cridReport = parentReportCustom[customReport.crid]

        if (cridReport.specified === undefined) {
          cridReport.specified = {}
        }

        // `specified` is definitely defined here, but TS needs this check
        if (cridReport?.specified !== undefined) {
          cridReport.specified[this.props.question] = newStyle
        }

        actions.reports.setCustom(assetUid, parentReportCustom, customReport.crid)
        this.setState({ isPending: true })
      }
    } else {
      const parentReportStyles = this.props.parentState.reportStyles
      if (parentReportStyles) {
        parentReportStyles.specified[this.props.question] = reset ? {} : this.state.reportStyle
        actions.reports.setStyle(assetUid, parentReportStyles)
        this.setState({ isPending: true })
      }
    }
  }

  onReportTypeChange(newType: ReportStyleName) {
    const newStyles = cloneDeep(this.state.reportStyle)
    newStyles.report_type = newType
    this.setState({ reportStyle: newStyles })
  }

  onReportColorsChange(newColors: string[]) {
    const newStyles = cloneDeep(this.state.reportStyle)
    newStyles.report_colors = newColors
    this.setState({ reportStyle: newStyles })
  }

  render() {
    return (
      <ModalNew opened size='lg' onClose={this.props.onClose} title={t('Question Style')}>
        <Tabs defaultValue={this.state.activeModalTab}>
          <Tabs.List>
            <ReportsModalTabs
              tabs={[ReportsModalTabNames['chart-type'], ReportsModalTabNames.colors]}
              activeTabName={this.state.activeModalTab}
              onRequestTabChange={this.toggleTab.bind(this)}
            />
          </Tabs.List>
          <Tabs.Panel pt='xl' value={ReportsModalTabNames['chart-type']}>
            <Center>
              <ReportTypeEditor style={this.state.reportStyle} onChange={this.onReportTypeChange.bind(this)} />
            </Center>
          </Tabs.Panel>
          <Tabs.Panel value={ReportsModalTabNames.colors}>
            <ReportColorsEditor style={this.state.reportStyle} onChange={this.onReportColorsChange.bind(this)} />
          </Tabs.Panel>
        </Tabs>
        <Stack>
          <Group pt='30px' justify='flex-end'>
            {(this.state.reportStyle.report_type || this.state.reportStyle.report_colors) && (
              <ButtonNew
                variant='danger'
                size='lg'
                onClick={this.saveSettings.bind(this, true)}
                loading={this.state.isPending}
              >
                {t('Reset')}
              </ButtonNew>
            )}
            <ButtonNew
              type='button'
              size='lg'
              onClick={this.saveSettings.bind(this, false)}
              loading={this.state.isPending}
            >
              {t('Save')}
            </ButtonNew>
          </Group>
        </Stack>
      </ModalNew>
    )
  }
}
