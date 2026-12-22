import { Anchor, Box } from '@mantine/core'
import { getFormBuilderAssetType } from '#/components/formBuilder/formBuilderUtils'
import { hasAssetAnyLocking, isAssetAllLocked } from '#/components/locking/lockingUtils'
import type { AssetTypeName } from '#/constants'
import { getSupportUrl } from '#/supportUrls'
import type { AssetResponse } from '../dataInterface'

interface FormbuilderAssetLabelProps {
  asset: AssetResponse | undefined
  desiredAssetType: AssetTypeName | undefined
}

export default function FormbuilderAssetLabel(props: FormbuilderAssetLabelProps) {
  if (!props.asset) {
    return null
  }

  const assetTypeLabel = getFormBuilderAssetType(props.asset.asset_type, props.desiredAssetType)?.label || t('asset')

  // Case 1: there is no asset yet (creating a new) or asset is not locked
  if (!props.asset.content || !hasAssetAnyLocking(props.asset.content)) {
    return <>{assetTypeLabel}</>
  }

  // Case 2: asset is locked fully or partially
  let lockedLabel = t('Partially locked ##type##').replace('##type##', assetTypeLabel)
  if (isAssetAllLocked(props.asset.content)) {
    lockedLabel = t('Fully locked ##type##').replace('##type##', assetTypeLabel)
  }

  return (
    <Box component='span' className='locked-asset-type-label'>
      <i className='k-icon k-icon-lock' />

      {lockedLabel}

      {getSupportUrl('libraryLocking') && (
        <Anchor href={getSupportUrl('libraryLocking')} target='_blank' data-tip={t('Read more about Locking')}>
          <i className='k-icon k-icon-help' />
        </Anchor>
      )}
    </Box>
  )
}
