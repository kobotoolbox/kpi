import type { PermissionResponse } from '#/dataInterface'
import AnonymousSubmission from '../anonymousSubmission.component'
import { usePublicPermToggle } from './usePublicPermToggle'

interface AnonymousSubmissionSettingsProps {
  publicPerms: PermissionResponse[]
  assetUid: string
  userCanShare: boolean
}

/** Controls whether anonymous submissions are allowed for this project. */
const AnonymousSubmissionSettings = (props: AnonymousSubmissionSettingsProps) => {
  const { isPending, hasPublicPerm, togglePublicPerm } = usePublicPermToggle(props.assetUid, props.publicPerms)

  return (
    <AnonymousSubmission
      checked={hasPublicPerm('add_submissions')}
      disabled={!props.userCanShare || isPending}
      onChange={() => togglePublicPerm('add_submissions')}
    />
  )
}

export default AnonymousSubmissionSettings
