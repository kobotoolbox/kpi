import React from 'react'

import { Navigate, Route } from 'react-router-dom'
import {
  ACCOUNT_ROUTES,
  AccountSettings,
  AddOnsRoute,
  ChangePasswordRoute,
  DataStorage,
  MembersDetails,
  OrganizationSettingsRoute,
  PlansRoute,
  SecurityRoute,
} from '#/account/routes.constants'
import { MemberRoleEnum } from '#/api/models/memberRoleEnum'
import { FeatureFlag, useFeatureFlag } from '#/featureFlags'
import { RequireOrgPermissions } from '#/router/RequireOrgPermissions.component'
import RequireAuth from '#/router/requireAuth'

export default function routes() {
  const isMembersActivityEnabled = useFeatureFlag(FeatureFlag.membersActivityEnabled)

  return (
    <>
      <Route path='' element={<Navigate to={ACCOUNT_ROUTES.ACCOUNT_SETTINGS} replace />} />
      <Route
        path={ACCOUNT_ROUTES.SECURITY}
        element={
          <RequireAuth>
            <SecurityRoute />
          </RequireAuth>
        }
      />
      <Route
        path={ACCOUNT_ROUTES.PLAN}
        index
        element={
          <RequireAuth>
            <RequireOrgPermissions validRoles={[MemberRoleEnum.owner]} redirectRoute={ACCOUNT_ROUTES.ACCOUNT_SETTINGS}>
              <PlansRoute />
            </RequireOrgPermissions>
          </RequireAuth>
        }
      />
      <Route
        path={ACCOUNT_ROUTES.ADD_ONS}
        index
        element={
          <RequireAuth>
            <RequireOrgPermissions validRoles={[MemberRoleEnum.owner]} redirectRoute={ACCOUNT_ROUTES.ACCOUNT_SETTINGS}>
              <AddOnsRoute />
            </RequireOrgPermissions>
          </RequireAuth>
        }
      />
      <Route
        path={ACCOUNT_ROUTES.USAGE}
        index
        element={
          <RequireAuth>
            <RequireOrgPermissions
              validRoles={[MemberRoleEnum.owner, MemberRoleEnum.admin]}
              redirectRoute={ACCOUNT_ROUTES.ACCOUNT_SETTINGS}
            >
              <DataStorage activeRoute={ACCOUNT_ROUTES.USAGE} />
            </RequireOrgPermissions>
          </RequireAuth>
        }
      />
      <Route
        path={ACCOUNT_ROUTES.USAGE_PROJECT_BREAKDOWN}
        element={
          <RequireAuth>
            <RequireOrgPermissions
              validRoles={[MemberRoleEnum.owner, MemberRoleEnum.admin]}
              redirectRoute={ACCOUNT_ROUTES.ACCOUNT_SETTINGS}
            >
              <DataStorage activeRoute={ACCOUNT_ROUTES.USAGE_PROJECT_BREAKDOWN} />
            </RequireOrgPermissions>
          </RequireAuth>
        }
      />
      <Route
        path={ACCOUNT_ROUTES.ACCOUNT_SETTINGS}
        element={
          <RequireAuth>
            <AccountSettings />
          </RequireAuth>
        }
      />
      <Route
        path={ACCOUNT_ROUTES.CHANGE_PASSWORD}
        element={
          <RequireAuth>
            <ChangePasswordRoute />
          </RequireAuth>
        }
      />
      <Route
        path={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS}
        element={
          <RequireAuth>
            <RequireOrgPermissions mmoOnly redirectRoute={ACCOUNT_ROUTES.ACCOUNT_SETTINGS}>
              <MembersDetails activeRoute={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS} />
            </RequireOrgPermissions>
          </RequireAuth>
        }
      />
      {isMembersActivityEnabled && (
        <Route
          path={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS_ACTIVITY}
          element={
            <RequireAuth>
              <RequireOrgPermissions
                validRoles={[MemberRoleEnum.owner, MemberRoleEnum.admin]}
                mmoOnly
                redirectRoute={ACCOUNT_ROUTES.ACCOUNT_SETTINGS}
              >
                <MembersDetails activeRoute={ACCOUNT_ROUTES.ORGANIZATION_MEMBERS_ACTIVITY} />
              </RequireOrgPermissions>
            </RequireAuth>
          }
        />
      )}
      <Route
        path={ACCOUNT_ROUTES.ORGANIZATION_SETTINGS}
        element={
          <RequireAuth>
            <RequireOrgPermissions
              validRoles={[MemberRoleEnum.owner, MemberRoleEnum.admin]}
              mmoOnly
              redirectRoute={ACCOUNT_ROUTES.ACCOUNT_SETTINGS}
            >
              <OrganizationSettingsRoute />
            </RequireOrgPermissions>
          </RequireAuth>
        }
      />
    </>
  )
}
