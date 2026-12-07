import { FocusTrap, Group, Stack, Switch, Text } from '@mantine/core'
import { useDisclosure, useId } from '@mantine/hooks'
import ButtonNew from '#/components/common/ButtonNew'
import ModalNew from '#/components/common/ModalNew'
import TextInput from '#/components/common/TextInput'
import { ROOT_URL } from '#/constants'
import type { PermissionResponse } from '#/dataInterface'
import { KOBO_NESTED_MODAL_PROPS } from '#/theme/kobo/Modal'
import { usePublicPermToggle } from './usePublicPermToggle'

interface PublicShareSettingsProps {
  publicPerms: PermissionResponse[]
  assetUid: string
  userCanShare: boolean
}

/** Public access switches. Making submissions public asks for confirmation first. */
export default function PublicShareSettings({ publicPerms, assetUid, userCanShare }: PublicShareSettingsProps) {
  const [isConfirmOpened, { open: openConfirm, close: closeConfirm }] = useDisclosure()
  const { hasPublicPerm, isPublicPermPending, togglePublicPerm } = usePublicPermToggle(assetUid, publicPerms)
  const publicDataLabelId = useId()
  const publicDataDescriptionId = useId()

  const anonCanView = hasPublicPerm('view_asset')
  const anonCanViewData = hasPublicPerm('view_submissions')

  const onPublicDataChange = () => {
    if (isPublicPermPending('view_submissions')) {
      return
    }
    // Only making data public needs confirming
    if (anonCanViewData) {
      togglePublicPerm('view_submissions')
    } else {
      openConfirm()
    }
  }

  const confirmMakeDataPublic = () => {
    closeConfirm()
    togglePublicPerm('view_submissions')
  }

  // Pending switches stay enabled, as disabling the focused one drops keyboard focus to `<body>`
  return (
    <Stack gap='sm'>
      <Switch
        checked={anonCanView}
        disabled={!userCanShare}
        aria-busy={isPublicPermPending('view_asset')}
        onChange={() => togglePublicPerm('view_asset')}
        label={t('Anyone can view this form')}
      />

      <Switch
        checked={anonCanViewData}
        disabled={!userCanShare}
        aria-busy={isPublicPermPending('view_submissions')}
        onChange={onPublicDataChange}
        // Mantine renders the description inside the switch's `<label>`, which would make it part of the name. The
        // spans carry the ids, as Switch doesn't pass `attributes` on to its label and description.
        aria-labelledby={publicDataLabelId}
        aria-describedby={publicDataDescriptionId}
        label={<span id={publicDataLabelId}>{t('Anyone can view submissions made to this form')}</span>}
        description={
          <span id={publicDataDescriptionId}>
            {t(
              'Anyone with the link can view or download all submissions to this project without signing in. Do not enable this if your data includes sensitive information.',
            )}
          </span>
        }
      />

      {anonCanView && <TextInput label={t('Shareable link')} readOnly value={`${ROOT_URL}/#/forms/${assetUid}`} />}

      <ModalNew
        opened={isConfirmOpened}
        onClose={closeConfirm}
        title={t('Make submission data public?')}
        size='sm'
        {...KOBO_NESTED_MODAL_PROPS}
      >
        {/* We don't want "x" button to get focus (see https://mantine.dev/core/modal/#initial-focus) */}
        <FocusTrap.InitialFocus />

        <Stack>
          <Text>
            {t(
              'Anyone with the link will be able to view and download all submissions to this project, including media attachments, without signing in.',
            )}
          </Text>

          <Group justify='flex-end'>
            <ButtonNew size='md' variant='outline' onClick={closeConfirm}>
              {t('Cancel')}
            </ButtonNew>

            <ButtonNew size='md' variant='danger' onClick={confirmMakeDataPublic}>
              {t('Make public')}
            </ButtonNew>
          </Group>
        </Stack>
      </ModalNew>
    </Stack>
  )
}
