import type { QueryClient } from '@tanstack/react-query'
import {
  type MeAssetSettingsUpdateMutationVariables,
  getMeAssetSettingsUpdateMutationKey,
} from '#/api/react-query/user-team-organization-usage'

/** Unfinished saves of one asset's settings for `displayType`. A settling save still counts. */
export const countPendingAssetSettingsSaves = (client: QueryClient, uidAsset: string, displayType: string) =>
  client.isMutating({
    mutationKey: getMeAssetSettingsUpdateMutationKey(),
    predicate: ({ state }) => {
      const variables = state.variables as MeAssetSettingsUpdateMutationVariables | undefined
      return variables?.uidAsset === uidAsset && variables.displayType === displayType
    },
  })
