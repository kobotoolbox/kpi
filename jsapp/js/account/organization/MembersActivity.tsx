import { Group } from '@mantine/core'
import { keepPreviousData } from '@tanstack/react-query'
import { escape } from 'lodash-es'
import { useState } from 'react'
import UniversalTable, { DEFAULT_PAGE_SIZE, type UniversalTableColumn } from '#/UniversalTable'
import type { OrganizationMembershipLogResponse } from '#/api/models/organizationMembershipLogResponse'
import { useOrganizationsMembershipLogsList } from '#/api/react-query/user-team-organization-usage'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import AvatarMessage from '#/components/activity/AvatarMessage'
import Modal from '#/components/common/Modal'
import { formatTime } from '#/utils'
import styles from './membersActivity.module.scss'

const MembersActivity = () => {
  const [organization] = useOrganizationAssumed()
  const [pagination, setPagination] = useState({
    limit: DEFAULT_PAGE_SIZE,
    start: 0,
  })
  const [detailsModalData, setDetailsModalData] = useState<OrganizationMembershipLogResponse | null>(null)

  const getMessage = (data: OrganizationMembershipLogResponse) => {
    const bold = (value = '') => `<strong>${escape(value)}</strong>`
    let message

    switch (data.action) {
      case 'remove-member':
        message = t('##username## removed ##modifiedUserUsername##')
        break
      case 'update-member-role':
        message = t('##username## changed the role of ##modifiedUserUsername## from ##prevRole## to ##newRole##')
        break
      case 'accept-member-invite':
        message = t('##modifiedUserUsername## accepted the invitation and joined as ##newRole##')
        break
      default:
        message = t('##username## invited ##modifiedUserEmail## as ##newRole##')
    }

    message = message
      .replace('##username##', bold(data.username))
      .replace('##modifiedUserUsername##', bold(data.metadata.modified_user_username))
      .replace('##modifiedUserEmail##', bold(data.metadata.recipient_email))
      .replace('##prevRole##', bold(data.metadata.previous_role))
      .replace('##newRole##', bold(data.metadata.new_role))

    return message
  }

  const columns: Array<UniversalTableColumn<OrganizationMembershipLogResponse>> = [
    {
      key: 'user_uid',
      label: 'Event Description',
      cellFormatter: (data: OrganizationMembershipLogResponse) => (
        <AvatarMessage
          message={getMessage(data)}
          username={data.username}
          onShowDetails={() => setDetailsModalData(data)}
        />
      ),
    },
    {
      key: 'date_created',
      label: 'Date',
      cellFormatter: (data: OrganizationMembershipLogResponse) => formatTime(data.date_created),
    },
  ]

  const queryResult = useOrganizationsMembershipLogsList(
    organization.id,
    { ...pagination },
    {
      query: {
        placeholderData: keepPreviousData,
      },
    },
  )
  return (
    <div className={styles.root}>
      <Group component='header' className={styles.header} justify='space-between'>
        <h2 className={styles.headerText}>{t('Activity')}</h2>
      </Group>
      {detailsModalData && (
        <Modal
          size='lg'
          opened
          onClose={() => setDetailsModalData(null)}
          title={<AvatarMessage message={getMessage(detailsModalData)} username={detailsModalData.username} />}
        >
          <section className={styles.detailsModalContent}>
            <pre>{JSON.stringify(detailsModalData, null, '  ')}</pre>
          </section>
        </Modal>
      )}
      <UniversalTable<OrganizationMembershipLogResponse>
        pagination={pagination}
        setPagination={setPagination}
        columns={columns}
        queryResult={queryResult}
        spinnerVisibility='loading'
      />
    </div>
  )
}

export default MembersActivity
