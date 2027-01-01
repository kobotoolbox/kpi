import { Tabs } from '@mantine/core'
import { useNavigate } from 'react-router-dom'
import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import { useOrganizationAssumed } from '#/api/useOrganizationAssumed'
import { FeatureFlag, useFeatureFlag } from '#/featureFlags'
import { ACCOUNT_ROUTES } from '../routes.constants'
import MembersActivity from './MembersActivity'
import MembersRoute from './MembersRoute'

interface MembersTabsProps {
  activeRoute: string
}

const membersTopTabs = ({ activeRoute }: MembersTabsProps) => {
  const navigate = useNavigate()
  const [organization] = useOrganizationAssumed()
  const isMembersActivityEnabled = useFeatureFlag(FeatureFlag.membersActivityEnabled)

  const handleTabChange = (route: string | null) => {
    if (!route) return
    navigate(route)
  }

  if (!isMembersActivityEnabled) {
    return <MembersRoute />
  }

  const showActivityTab =
    organization.request_user_role === MemberRoleEnum.owner || organization.request_user_role === MemberRoleEnum.admin

  return (
    <Tabs size='lg' value={activeRoute} onChange={handleTabChange} pt={20} ml={40} mr={40} keepMounted={false}>
      <Tabs.List ml={10} mr={10}>
        <Tabs.Tab value={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS}>{t('Members')}</Tabs.Tab>
        {showActivityTab && <Tabs.Tab value={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS_ACTIVITY}>{t('Activity')}</Tabs.Tab>}
      </Tabs.List>
      <Tabs.Panel value={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS}>
        <MembersRoute />
      </Tabs.Panel>
      {showActivityTab && (
        <Tabs.Panel value={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS_ACTIVITY}>
          <MembersActivity />
        </Tabs.Panel>
      )}
    </Tabs>
  )
}

export default membersTopTabs
