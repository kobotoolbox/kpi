import './submissionDataTable.scss'

import React from 'react'

import { Group } from '@mantine/core'
import autoBind from 'react-autobind'
import { getRowName, renderQuestionTypeIcon } from '#/assetUtils'
import AttachmentActionsDropdown from '#/attachments/AttachmentActionsDropdown'
import DeletedAttachment from '#/attachments/deletedAttachment.component'
import bem, { makeBem } from '#/bem'
import MenuItemProcessing from '#/components/common/MenuItemProcessing'
import MoreActionsMenu from '#/components/common/MoreActionsMenu'
import SimpleTable from '#/components/common/SimpleTable'
import {
  getRepeatGroupProcessingUnavailableMessage,
  isInRepeatGroup,
} from '#/components/processing/common/questionType'
import { isNlpSupported } from '#/components/processing/common/utils'
import {
  DISPLAY_GROUP_TYPES,
  DisplayGroup,
  getMediaAttachment,
  getSubmissionDisplayData,
  stripRepeatIndices,
} from '#/components/submissions/submissionUtils'
import type { DisplayResponse } from '#/components/submissions/submissionUtils'
import { METADATA_COLUMN_LABELS } from '#/components/submissions/tableConstants'
import { getMetadataColumns } from '#/components/submissions/tableUtils'
import { META_QUESTION_TYPES, QUESTION_TYPES, RANK_LEVEL_TYPE, SCORE_ROW_TYPE } from '#/constants'
import type { AnyRowTypeName, MetaQuestionTypeName } from '#/constants'
import type { AssetResponse, SubmissionResponse } from '#/dataInterface'
import { formatDate, formatTimeDate, getSubmissionRootUuid } from '#/utils'
import AudioPlayer from '../../common/audioPlayer'

bem.SubmissionDataTable = makeBem(null, 'submission-data-table')
bem.SubmissionDataTable__row = makeBem(bem.SubmissionDataTable, 'row')
bem.SubmissionDataTable__column = makeBem(bem.SubmissionDataTable, 'column')
bem.SubmissionDataTable__XMLName = makeBem(bem.SubmissionDataTable, 'xml-name')
bem.SubmissionDataTable__value = makeBem(bem.SubmissionDataTable, 'value')

/** A geopoint answer: latitude and longitude, then optional altitude and accuracy, all space separated. */
function isGeopointValue(value: unknown): value is string {
  if (typeof value !== 'string') {
    return false
  }
  const parts = value.split(' ')
  return parts.length >= 2 && parts.length <= 4 && parts.every((part) => part !== '' && Number.isFinite(Number(part)))
}

interface SubmissionDataTableProps {
  asset: AssetResponse
  submissionData: SubmissionResponse
  translationIndex: number
  showXMLNames?: boolean
  onAttachmentDeleted: (attachmentUid: string) => void
}

/**
 * This is a table that displays all data for single submission. It is currently
 * being used int Single Submission Modal.
 */
class SubmissionDataTable extends React.Component<SubmissionDataTableProps> {
  constructor(props: SubmissionDataTableProps) {
    super(props)
    autoBind(this)
  }

  renderGroup(item: DisplayGroup, itemIndex?: number) {
    return (
      <bem.SubmissionDataTable__row m={['group', `type-${item.type}`]} key={`${item.name}__${itemIndex}`} dir='auto'>
        {item.name !== null && (
          <bem.SubmissionDataTable__row m='group-label'>
            {item.label}
            {this.props.showXMLNames && (
              <bem.SubmissionDataTable__XMLName>{item.name}</bem.SubmissionDataTable__XMLName>
            )}
          </bem.SubmissionDataTable__row>
        )}

        {item.type === DISPLAY_GROUP_TYPES.group_root && (
          <bem.SubmissionDataTable__row m={['columns', 'column-names']}>
            <bem.SubmissionDataTable__column m='type'>{t('Type')}</bem.SubmissionDataTable__column>

            <bem.SubmissionDataTable__column m='label'>{t('Question')}</bem.SubmissionDataTable__column>

            <bem.SubmissionDataTable__column m='data'>{t('Response')}</bem.SubmissionDataTable__column>
          </bem.SubmissionDataTable__row>
        )}

        <bem.SubmissionDataTable__row m='group-children'>
          {item.children?.map((child, index) => {
            if (child instanceof DisplayGroup) {
              return this.renderGroup(child, index)
            } else {
              return this.renderResponse(child, index)
            }
          })}
        </bem.SubmissionDataTable__row>
      </bem.SubmissionDataTable__row>
    )
  }

  renderResponse(item: DisplayResponse, itemIndex: number) {
    return (
      <bem.SubmissionDataTable__row
        m={['columns', 'response', `type-${item.type}`]}
        key={`${item.name}__${itemIndex}`}
        dir='auto'
      >
        <bem.SubmissionDataTable__column m='type'>
          {item.type !== null && renderQuestionTypeIcon(item.type)}
        </bem.SubmissionDataTable__column>

        <bem.SubmissionDataTable__column m='label'>
          {item.label}
          {/* `background-geopoint` questions don't have a label, but we don't want to display empty space */}
          {!item.label && item.type === 'background-geopoint' && QUESTION_TYPES['background-geopoint'].label}

          {this.props.showXMLNames && <bem.SubmissionDataTable__XMLName>{item.name}</bem.SubmissionDataTable__XMLName>}
        </bem.SubmissionDataTable__column>

        <bem.SubmissionDataTable__column m={['data', `type-${item.type}`]}>
          {this.renderResponseData(item)}
        </bem.SubmissionDataTable__column>
      </bem.SubmissionDataTable__row>
    )
  }

  renderResponseData(item: DisplayResponse) {
    if (item.data === null || item.data === undefined) {
      return null
    }

    if (typeof item.data !== 'string') {
      // We are only expecting strings at this point in the code, if we get
      // anything else, we fall back to displaying raw data as a string (better
      // than displaying nothing)
      return String(item.data)
    }

    let choice

    switch (item.type) {
      case QUESTION_TYPES.select_one.id:
      case SCORE_ROW_TYPE:
      case RANK_LEVEL_TYPE:
        choice = this.findChoice(item.listName, item.data)
        if (choice) {
          return (
            <bem.SubmissionDataTable__value>
              {choice.label?.[this.props.translationIndex] || choice.name}
            </bem.SubmissionDataTable__value>
          )
        } else {
          console.error(`Choice not found for "${item.listName}" and "${item.data}".`)
          // fallback to raw data to display anything meaningful
          return item.data
        }
      case QUESTION_TYPES.select_multiple.id:
        return (
          <ul>
            {/* Dropping empty pieces keeps stray spaces in the stored response from becoming blank bullets. */}
            {item.data
              .split(' ')
              .filter((answer) => answer !== '')
              .map((answer, answerIndex) => {
                choice = this.findChoice(item.listName, answer)
                if (!choice) {
                  // Not always a bug: the choice may have been renamed or
                  // removed after this submission came in.
                  console.error(`Choice not found for "${item.listName}" and "${answer}".`)
                }
                // Unmatched answers still get their own `<li>` with the raw
                // value, so the list accounts for everything that was selected.
                // A bare string here would be invalid markup inside the `<ul>`.
                return (
                  <li key={answerIndex}>
                    <bem.SubmissionDataTable__value>
                      {choice?.label?.[this.props.translationIndex] || answer}
                    </bem.SubmissionDataTable__value>
                  </li>
                )
              })}
          </ul>
        )
      case QUESTION_TYPES.date.id:
        return <bem.SubmissionDataTable__value>{formatDate(item.data, false)}</bem.SubmissionDataTable__value>
      case QUESTION_TYPES.datetime.id:
        return <bem.SubmissionDataTable__value>{formatTimeDate(item.data)}</bem.SubmissionDataTable__value>
      case QUESTION_TYPES.image.id:
      case QUESTION_TYPES.audio.id:
      case QUESTION_TYPES.video.id:
      case QUESTION_TYPES.file.id:
        return this.renderAttachment(item.type, item.data, item.xpath)
      case QUESTION_TYPES.text.id:
        return this.renderTextResponse(item.data, item.xpath)
      case QUESTION_TYPES.geopoint.id:
      case QUESTION_TYPES.geotrace.id:
      case QUESTION_TYPES.geoshape.id:
      case QUESTION_TYPES['background-geopoint'].id:
        return this.renderPointsData(item.data)
      default:
        // all types not specified above just returns raw data
        return <bem.SubmissionDataTable__value>{item.data}</bem.SubmissionDataTable__value>
    }
  }

  findChoice(listName: string | undefined, choiceName: string) {
    return this.props.asset.content?.choices?.find(
      (choice) => choice.name === choiceName && choice.list_name === listName,
    )
  }

  renderPointsData(data: string) {
    const pointsArray: string[][] = data.split(';').map((pointString) => pointString.split(' '))

    return (
      <SimpleTable
        head={[t('Point'), t('latitude (x.y °):'), t('longitude (x.y °):'), t('altitude (m):'), t('accuracy (m):')]}
        body={pointsArray.map((pointArray, pointIndex) => [
          <>
            P<sub>{pointIndex + 1}</sub>
          </>,
          ...pointArray,
        ])}
      />
    )
  }

  renderAttachment(type: AnyRowTypeName | null, filename: string, xpath: string) {
    const attachment = getMediaAttachment(this.props.submissionData, filename, xpath)

    // In the case that an attachment is missing, don't crash the page
    if (typeof attachment !== 'object') return attachment

    if (!attachment || typeof attachment.download_url !== 'string') return null

    if (attachment.is_deleted) {
      return (
        <Group>
          <DeletedAttachment />
        </Group>
      )
    }

    const attachmentShortFilename = attachment.filename.split('/').pop()

    return (
      <>
        {type === QUESTION_TYPES.audio.id && (
          <Group w='100%'>
            <AudioPlayer mediaURL={attachment?.download_url} />

            <span className='print-only'>{attachmentShortFilename}</span>
          </Group>
        )}

        {type === QUESTION_TYPES.image.id && (
          <>
            <a href={attachment.download_url} target='_blank'>
              <img src={attachment.download_medium_url} />
            </a>
            <span className='print-only'>{attachmentShortFilename}</span>
          </>
        )}

        {type === QUESTION_TYPES.video.id && (
          <>
            <video src={attachment.download_url} controls />
            <span className='print-only'>{attachmentShortFilename}</span>
          </>
        )}

        {type === QUESTION_TYPES.file.id && (
          <a href={attachment.download_url} target='_blank'>
            {filename}
          </a>
        )}

        {type !== null && (
          <AttachmentActionsDropdown
            asset={this.props.asset}
            submission={this.props.submissionData}
            attachmentUid={attachment.uid}
            showProcessingAction
            onDeleted={() => {
              this.props.onAttachmentDeleted(attachment.uid)
            }}
          />
        )}
      </>
    )
  }

  renderTextResponse(text: string, xpath: string) {
    // Strip any repeat-instance index to get the question's static survey xpath.
    const questionXpath = stripRepeatIndices(xpath)

    return (
      <Group wrap='nowrap' align='flex-start' w='100%'>
        <bem.SubmissionDataTable__value style={{ flex: 1, minWidth: 0 }}>{text}</bem.SubmissionDataTable__value>

        {text && isNlpSupported(QUESTION_TYPES.text.id) && (
          <MoreActionsMenu className='hide-on-print'>
            <MenuItemProcessing
              assetUid={this.props.asset.uid}
              xpath={questionXpath}
              submissionEditId={getSubmissionRootUuid(this.props.submissionData)}
              disabledReason={
                isInRepeatGroup(this.props.asset, xpath, this.props.submissionData)
                  ? getRepeatGroupProcessingUnavailableMessage()
                  : undefined
              }
            />
          </MoreActionsMenu>
        )}
      </Group>
    )
  }

  renderMetaResponse(dataName: MetaQuestionTypeName | string, label: string) {
    // Only meta questions have a survey row (and thus an icon) - the additional
    // submission properties like `_id` are added by Back end, so they get no icon.
    const questionType = this.props.asset.content?.survey?.find((row) => getRowName(row) === dataName)?.type
    const value = this.props.submissionData[dataName]
    // Older submissions keep it after the form drops the row, leaving only the name to go by
    const isStartGeopoint =
      questionType === META_QUESTION_TYPES['start-geopoint'] ||
      (questionType === undefined && dataName === META_QUESTION_TYPES['start-geopoint'])

    return (
      <bem.SubmissionDataTable__row m={['columns', 'response', 'metadata']} key={dataName} dir='auto'>
        <bem.SubmissionDataTable__column m='type'>
          {questionType !== undefined && renderQuestionTypeIcon(questionType)}
        </bem.SubmissionDataTable__column>

        <bem.SubmissionDataTable__column m='label'>
          {label}
          {this.props.showXMLNames && <bem.SubmissionDataTable__XMLName>{dataName}</bem.SubmissionDataTable__XMLName>}
        </bem.SubmissionDataTable__column>

        <bem.SubmissionDataTable__column m='data'>
          {/* Same table as geopoint answers, but only for real coordinates: a deleted question may share the name */}
          {isStartGeopoint && isGeopointValue(value) ? (
            this.renderPointsData(value)
          ) : (
            <bem.SubmissionDataTable__value>{value}</bem.SubmissionDataTable__value>
          )}
        </bem.SubmissionDataTable__column>
      </bem.SubmissionDataTable__row>
    )
  }

  render() {
    const displayData = getSubmissionDisplayData(
      this.props.asset,
      this.props.translationIndex,
      this.props.submissionData,
    )

    // These rows used to be hardcoded here, which meant the modal showed rows
    // the form doesn't even define (e.g. `today`) and in an order of its own.
    // Deriving them keeps this in sync with Data Table (see `orderColumns` in
    // `tableUtils.ts`). We pass the submission in, so that a submission made
    // with an older form version still shows its own metadata.
    const metadataColumns = getMetadataColumns(this.props.asset, [this.props.submissionData])

    return (
      <bem.SubmissionDataTable>
        {this.renderGroup(displayData)}

        {metadataColumns.map((columnName) =>
          this.renderMetaResponse(columnName, METADATA_COLUMN_LABELS[columnName] || columnName),
        )}
      </bem.SubmissionDataTable>
    )
  }
}

export default SubmissionDataTable
