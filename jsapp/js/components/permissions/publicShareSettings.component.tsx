import { Box, FocusTrap, Group, Stack, Switch, Text, Tooltip, VisuallyHidden } from '@mantine/core'
import { useDisclosure, useId } from '@mantine/hooks'
import { IconInfoCircle } from '@tabler/icons-react'
import ButtonNew from '#/components/common/ButtonNew'
import KoboIcon from '#/components/common/KoboIcon'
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
  const { isPending, hasPublicPerm, togglePublicPerm } = usePublicPermToggle(assetUid, publicPerms)
  const dataWarningId = useId()

  const dataWarningText = t(
    'Anyone with the link can view or download all submissions to this project without signing in. Do not enable this if your data includes sensitive information.',
  )

  const anonCanView = hasPublicPerm('view_asset')
  const anonCanViewData = hasPublicPerm('view_submissions')

  const confirmMakeDataPublic = () => {
    closeConfirm()
    togglePublicPerm('view_submissions')
  }

  return (
    <Stack gap='sm'>
      <Switch
        checked={anonCanView}
        disabled={!userCanShare || isPending}
        onChange={() => togglePublicPerm('view_asset')}
        label={t('Anyone can view this form')}
      />

      <Group gap='xs' wrap='nowrap'>
        <Switch
          checked={anonCanViewData}
          disabled={!userCanShare || isPending}
          // Only making data public needs confirming
          onChange={() => (anonCanViewData ? togglePublicPerm('view_submissions') : openConfirm())}
          label={t('Anyone can view submissions made to this form')}
          aria-describedby={dataWarningId}
        />

        {/* Hover and touch only, so keyboard and screen reader users get the same text via `aria-describedby` */}
        <Tooltip label={dataWarningText} multiline w={300} events={{ hover: true, focus: false, touch: true }}>
          <Box component='span' display='inline-flex' c='blue.5'>
            <KoboIcon icon={IconInfoCircle} size='sm' aria-hidden />
          </Box>
        </Tooltip>
        <VisuallyHidden id={dataWarningId}>{dataWarningText}</VisuallyHidden>
      </Group>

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
