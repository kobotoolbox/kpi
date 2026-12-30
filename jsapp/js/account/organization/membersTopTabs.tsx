import { Tabs } from '@mantine/core'
import { useNavigate } from 'react-router-dom'
import { FeatureFlag, useFeatureFlag } from '#/featureFlags'
import { ACCOUNT_ROUTES } from '../routes.constants'
import MembersActivity from './MembersActivity'
import MembersRoute from './MembersRoute'

interface MembersTabsProps {
  activeRoute: string
}

const membersTopTabs = ({ activeRoute }: MembersTabsProps) => {
  const navigate = useNavigate()
  const isMembersActivityEnabled = useFeatureFlag(FeatureFlag.membersActivityEnabled)

  const handleTabChange = (route: string | null) => {
    if (!route) return
    navigate(route)
  }

  return (
    <Tabs size='lg' value={activeRoute} onChange={handleTabChange} pt={20} ml={40} mr={40} keepMounted={false}>
      <Tabs.List ml={10} mr={10}>
        <Tabs.Tab value={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS}>{t('Members')}</Tabs.Tab>
        {isMembersActivityEnabled && (
          <Tabs.Tab value={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS_ACTIVITY}>{t('Activity')}</Tabs.Tab>
        )}
      </Tabs.List>
      <Tabs.Panel value={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS}>
        <MembersRoute />
      </Tabs.Panel>
      {isMembersActivityEnabled && (
        <Tabs.Panel value={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS_ACTIVITY}>
          <MembersActivity />
        </Tabs.Panel>
      )}
    </Tabs>
  )
}

export default membersTopTabs
