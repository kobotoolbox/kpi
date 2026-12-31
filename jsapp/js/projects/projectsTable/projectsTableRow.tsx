import React from 'react'

import cx from 'classnames'
import { Link } from 'react-router-dom'
import assetUtils from '#/assetUtils'
import CheckboxNew from '#/components/common/CheckboxNew'
import AssetName from '#/components/common/assetName'
import AssetStatusBadge from '#/components/common/assetStatusBadge'
import Avatar from '#/components/common/avatar'
import Badge from '#/components/common/badge'
import type { AssetResponse, ProjectViewAsset } from '#/dataInterface'
import { PROJECT_FIELDS } from '#/projects/projectViews/constants'
import type { ProjectFieldDefinition, ProjectFieldName } from '#/projects/projectViews/constants'
import { ROUTES } from '#/router/routerConstants'
import { formatTime, recordValues } from '#/utils'
import styles from './projectsTableRow.module.scss'

interface ProjectsTableRowProps {
  asset: AssetResponse | ProjectViewAsset
  highlightedFields: ProjectFieldName[]
  visibleFields: ProjectFieldName[]
  isSelected: boolean
  onSelectRequested: (isSelected: boolean) => void
}

export default function ProjectsTableRow(props: ProjectsTableRowProps) {
  const toggleCheckbox = () => {
    props.onSelectRequested(!props.isSelected)
  }

  const renderColumnContent = (field: ProjectFieldDefinition) => {
    // TODO: for some of the fields, instead of relying on hardcoded properties to read data from, we could use the ones
    // already existing: `apiFilteringName` and `apiOrderingName`. Maybe add `apiReadingDataName` or something…
    switch (field.name) {
      case 'name':
        return (
          <Link to={ROUTES.FORM_SUMMARY.replace(':uid', props.asset.uid)}>
            <AssetName asset={props.asset} />
          </Link>
        )
      case 'description':
        return props.asset.settings.description
      case 'status':
        return <AssetStatusBadge deploymentStatus={props.asset.deployment_status} />
      case 'ownerUsername':
        // No "me" label for own projects: the filter only matches real usernames.
        return <Avatar username={props.asset.owner_label} size='s' isUsernameVisible />
      case 'ownerFullName':
        return 'owner__name' in props.asset ? props.asset.owner__name : null
      case 'ownerEmail':
        return 'owner__email' in props.asset ? props.asset.owner__email : null
      case 'ownerOrganization':
        return 'owner__organization' in props.asset ? props.asset.owner__organization : null
      case 'lastModifiedBy':
        if (props.asset.last_modified_by === null) {
          return null
        }
        return <Avatar username={props.asset.last_modified_by} size='s' isUsernameVisible />
      case 'createdBy':
        if (props.asset.created_by === null) {
          return null
        }
        return <Avatar username={props.asset.created_by} size='s' isUsernameVisible />
      case 'dateModified':
        return props.asset.date_modified ? formatTime(props.asset.date_modified) : '-'
      case 'dateDeployed':
        if ('date_deployed' in props.asset && props.asset.date_deployed) {
          return formatTime(props.asset.date_deployed)
        }
        return null
      case 'sector':
        return assetUtils.getSectorDisplayString(props.asset)
      case 'countries':
        if (Array.isArray(props.asset.settings.country)) {
          return props.asset.settings.country.map((country) => (
            <Badge key={country.value} color='light-storm' size='m' label={country.label} />
          ))
        } else if (typeof props.asset.settings.country === 'string') {
          ;<Badge color='light-storm' size='m' label={props.asset.settings.country} />
        }
        return null
      case 'languages':
        return assetUtils.getLanguagesDisplayString(props.asset)
      case 'submissions':
        if (props.asset.deployment__submission_count === null) {
          return null
        }
        return <Badge color='light-storm' size='m' label={props.asset.deployment__submission_count} />
      default:
        return null
    }
  }

  return (
    <div className={cx(styles.row, styles.rowTypeProject)}>
      {/* First column is always visible and displays a checkbox. */}
      <div
        className={styles.cell}
        data-field='checkbox'
        onClick={toggleCheckbox} // Treat whole cell as checkbox
      >
        <CheckboxNew
          checked={props.isSelected}
          onChange={(evt) => props.onSelectRequested(evt.currentTarget.checked)}
        />
      </div>

      {recordValues(PROJECT_FIELDS).map((field: ProjectFieldDefinition) => {
        // Hide not visible fields.
        if (!props.visibleFields.includes(field.name)) {
          return null
        }

        // All the columns that could have user content
        const isUserContent =
          field.name === 'name' ||
          field.name === 'description' ||
          field.name === 'ownerFullName' ||
          field.name === 'ownerOrganization'

        return (
          <div
            className={cx({
              [styles.cell]: true,
              [styles.cellHighlighted]: props.highlightedFields.includes(field.name),
            })}
            onClick={() => {
              if (field.name !== PROJECT_FIELDS.name.name) {
                toggleCheckbox()
              }
            }}
            // This attribute is being used for styling and for ColumnResizer
            data-field={field.name}
            key={field.name}
            dir={isUserContent ? 'auto' : undefined}
          >
            {renderColumnContent(field)}
          </div>
        )
      })}
    </div>
  )
}
