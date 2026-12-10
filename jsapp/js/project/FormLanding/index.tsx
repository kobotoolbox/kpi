import { Box, Code, Group, Stack } from '@mantine/core'
import { useQueryClient } from '@tanstack/react-query'
import React, { useEffect, useState } from 'react'
import DocumentTitle from 'react-document-title'
import toast from 'react-hot-toast'
import { useNavigate, useParams } from 'react-router-dom'
import { actions } from '#/actions'
import { ServerError } from '#/api/ServerError'
import type { ErrorDetail } from '#/api/models/errorDetail'
import type { ErrorValidation } from '#/api/models/errorValidation'
import { useAssetsPermissionAssignmentsBulkDestroy } from '#/api/react-query/manage-permissions'
import {
  getAssetsListQueryKey,
  getAssetsRetrieveQueryKey,
  useAssetsCreate,
  useAssetsDeploymentCreate,
  useAssetsDeploymentPartialUpdate,
  useAssetsRetrieve,
} from '#/api/react-query/manage-projects-and-library-content'
import { parsed } from '#/assetParserUtils'
import ButtonNew from '#/components/common/ButtonNew'
import ModalNew from '#/components/common/ModalNew'
import LoadingSpinner from '#/components/common/loadingSpinner'
import { openKoboConfirmModal } from '#/components/common/openKoboConfirmModal'
import { userCan, userCanRemoveSharedProject } from '#/components/permissions/utils'
import LimitNotifications from '#/components/usageLimits/limitNotifications.component'
import { ASSET_TYPES, AssetTypeName } from '#/constants'
import type { AssetResponse } from '#/dataInterface'
import { openFormLanguagesModal } from '#/project/FormLanguagesManager'
import { ROUTES } from '#/router/routerConstants'
import profileStore from '#/stores/profile'
import { replaceSupportEmail } from '#/textUtils'
import { notify } from '#/utils'
import FormLandingRedeploymentAlert from '../FormLandingRedeploymentAlert'
import FormLandingActions from './FormLandingActions'
import FormLandingClonePrompt from './FormLandingClonePrompt'
import FormLandingCollectData from './FormLandingCollectData'
import FormLandingHistory from './FormLandingHistory'
import FormLandingInfo from './FormLandingInfo'
import FormLandingLanguages from './FormLandingLanguages'
import FormLandingUnarchivePrompt from './FormLandingUnarchivePrompt'

export type FormLandingCloneAssetType = AssetTypeName.survey | AssetTypeName.template

// `type` identifies which prompt to render as each variant carries only that prompt's required data.
export type FormLandingPromptState =
  | { type: 'unarchive' }
  | { type: 'clone'; assetType: FormLandingCloneAssetType; versionUid?: string }

interface ErrorModalState {
  opened: boolean
  content: React.ReactNode | null
}

const EMPTY_ERROR_MODAL_STATE: ErrorModalState = { opened: false, content: null }

export default function FormLanding() {
  // Fallback for getting uid from URL, needed without WithRouter wrapper
  const { uid = '' } = useParams<{ uid: string }>()
  const [prompt, setPrompt] = useState<FormLandingPromptState | null>(null)
  const [cloneName, setCloneName] = useState('')
  const [errorModal, setErrorModal] = useState<ErrorModalState>(EMPTY_ERROR_MODAL_STATE)

  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const invalidateAssetQueries = () => {
    queryClient.invalidateQueries({ queryKey: getAssetsRetrieveQueryKey(uid) })
    queryClient.invalidateQueries({ queryKey: getAssetsListQueryKey() })
  }
  const assetQuery = useAssetsRetrieve(uid)

  useEffect(() => {
    const invalidateCurrentAsset = (assetUid: string) => {
      if (assetUid === uid) {
        void queryClient.invalidateQueries({ queryKey: getAssetsRetrieveQueryKey(uid) })
      }
    }

    // EditableForm (template replacement) still saves via the legacy actions.resources.updateAsset path and doesn't
    // invalidate the query. We have to contend with a listener until EditableForm is migrated to React Query.
    const unlistenUpdate = actions.resources.updateAsset.completed.listen((updatedAsset) => {
      invalidateCurrentAsset(updatedAsset.uid)
    })
    // Same as the above for uploading forms, except the file upload path emits loadAsset.completed
    const unlistenLoadAsset = actions.resources.loadAsset.completed.listen((loadedAsset) => {
      invalidateCurrentAsset(loadedAsset.uid)
    })

    // publicShareSettings.component and userPermissionRow.component still go through these legacy actions and don't
    // invalidate the query. Same situation as above until those are migrated.
    const unlistenAssign = actions.permissions.assignAssetPermission.completed.listen(invalidateCurrentAsset)
    const unlistenRemove = actions.permissions.removeAssetPermission.completed.listen(invalidateCurrentAsset)

    return () => {
      unlistenUpdate()
      unlistenLoadAsset()
      unlistenAssign()
      unlistenRemove()
    }
  }, [queryClient, uid])

  const asset = assetQuery.data?.status === 200 ? parsed({ ...assetQuery.data.data }) : undefined

  const createAssetMutation = useAssetsCreate({
    mutation: { onSettled: invalidateAssetQueries },
  })
  const bulkDestroyPermissionMutation = useAssetsPermissionAssignmentsBulkDestroy({
    mutation: { onSettled: invalidateAssetQueries },
    request: {
      body: JSON.stringify({ username: profileStore.currentAccount.username }),
      headers: { 'Content-Type': 'application/json' },
    },
  })
  const deployMutation = useAssetsDeploymentCreate({
    mutation: {
      onSettled: invalidateAssetQueries,
      onError: () => null,
    },
  })
  const redeploymentUpdateMutation = useAssetsDeploymentPartialUpdate({
    mutation: { onSettled: invalidateAssetQueries, onError: () => null },
  })

  const deploymentUpdateMutation = useAssetsDeploymentPartialUpdate({
    mutation: { onSettled: invalidateAssetQueries },
  })

  const callUnarchiveAsset = () => setPrompt({ type: 'unarchive' })

  const isCurrentVersionDeployed = (loadedAsset: AssetResponse) => {
    if (loadedAsset.deployment__active && loadedAsset.deployed_versions.count > 0 && loadedAsset.deployed_version_id) {
      const deployedVersion = loadedAsset.deployed_versions.results.find(
        (version) => version.uid === loadedAsset.deployed_version_id,
      )
      return deployedVersion?.content_hash === loadedAsset.version__content_hash
    }
    return false
  }
  const isFormRedeploymentNeeded = (loadedAsset: AssetResponse) =>
    !isCurrentVersionDeployed(loadedAsset) && userCan('change_asset', loadedAsset)

  const handleError = (err: ErrorDetail | ErrorValidation) => {
    const status = err instanceof ServerError ? err.response.status : undefined
    const body = err instanceof ServerError ? (err.parsedResponse as { error?: unknown } | null) : null

    // Only form validation errors are actionable by the user, so only those get the modal.
    if (status === 400 && typeof body?.error === 'string') {
      setErrorModal({
        opened: true,
        content: (
          <>
            <p>{t('Your form cannot be deployed because it contains errors:')}</p>
            <Code>{body.error}</Code>
          </>
        ),
      })
      return
    }

    const message =
      status === undefined
        ? t(
            'Could not deploy this form. Please check your connection and try again. If the problem persists, contact help@kobotoolbox.org',
          )
        : t(
            'Could not deploy this form (error ##status##). Please try again. If the problem persists, contact help@kobotoolbox.org',
          ).replace('##status##', String(status))
    notify.error(replaceSupportEmail(message))
  }

  // We need to manually call loadAsset.completed until assetStore has migrated to React Query.
  const deployAsset = (loadedAsset: AssetResponse) => {
    if (loadedAsset.has_deployment) {
      openKoboConfirmModal({
        title: t('Overwrite existing deployment'),
        children: (
          <>
            {t('This form has already been deployed. Are you sure you want overwrite the existing deployment?')}
            <br />
            <br />
            <strong>{t('This action cannot be undone.')}</strong>
          </>
        ),
        labels: { confirm: t('Ok'), cancel: t('Cancel') },
        onConfirm: () => {
          redeploymentUpdateMutation.mutate(
            { uidAsset: loadedAsset.uid, data: { active: true, version_id: loadedAsset.version_id ?? undefined } },
            {
              onSuccess: () => {
                actions.resources.loadAsset({ id: loadedAsset.uid }, true)
                notify(t('redeployed form'))
              },
              onError: (err) => {
                handleError(err)
              },
            },
          )
        },
      })
      return
    }

    // TODO: notify has no dismiss, so toast is imported directly
    const deployingToast = notify.warning(t('deploying to kobocat...'), { duration: 60 * 1000 })
    deployMutation.mutate(
      { uidAsset: loadedAsset.uid, data: { active: true } },
      {
        onSuccess: () => {
          actions.resources.loadAsset({ id: loadedAsset.uid }, true)
          toast.dismiss(deployingToast)
          notify(t('deployed form'))
          navigate(`/forms/${loadedAsset.uid}`)
        },
        onError: (err) => {
          toast.dismiss(deployingToast)
          handleError(err)
        },
      },
    )
  }

  const cloneAsset = (assetType: FormLandingCloneAssetType, versionUid?: string) => {
    if (!asset) return
    setCloneName(assetType === ASSET_TYPES.template.id ? asset.name || '' : `${t('Clone of')} ${asset.name || ''}`)
    setPrompt({ type: 'clone', assetType, versionUid })
  }

  const submitClone = () => {
    if (!asset || prompt?.type !== 'clone') return
    const data = {
      name: cloneName || asset.name || '',
      clone_from: asset.uid,
      asset_type: prompt.assetType,
      ...(prompt.versionUid ? { clone_from_version_id: prompt.versionUid } : {}),
    }
    createAssetMutation.mutate(
      { data },
      {
        onSuccess: (response) => {
          if (response.status !== 201) {
            notify.error(t('Failed to clone project'))
            return
          }
          setPrompt(null)
          if (prompt.assetType === ASSET_TYPES.survey.id) {
            navigate(ROUTES.FORM_LANDING.replace(':uid', response.data.uid))
          } else {
            navigate(ROUTES.LIBRARY)
          }
        },
      },
    )
  }

  const confirmUnarchive = () =>
    deploymentUpdateMutation.mutate(
      { uidAsset: uid, data: { active: true } },
      {
        onSuccess: () => {
          actions.resources.loadAsset({ id: uid }, true)
          setPrompt(null)
        },
      },
    )

  const showLanguagesModal = () => {
    if (asset) {
      openFormLanguagesModal(asset)
    }
  }

  const removeSharedProject = (loadedAsset: AssetResponse) => {
    bulkDestroyPermissionMutation.mutate(
      { uidAsset: loadedAsset.uid },
      {
        onSuccess: () => navigate(ROUTES.FORMS),
      },
    )
  }

  const closeErrorModal = () => setErrorModal(EMPTY_ERROR_MODAL_STATE)

  if (!asset) {
    return <LoadingSpinner />
  }

  const docTitle = asset.name || t('Untitled')
  const userCanEdit = userCan('change_asset', asset)
  const isLoggedIn = profileStore.isLoggedIn

  return (
    <>
      <DocumentTitle title={`${docTitle} | ${t('Form')} | KoboToolbox`}>
        <Box className='form-view form-view--form'>
          <LimitNotifications />
          <Box className='form-view__row'>
            <Box className='form-view__cell form-view__cell--columns form-view__cell--first'>
              <Box className='form-view__cell form-view__cell--label'>
                {asset.deployment__active
                  ? t('Current version')
                  : asset.has_deployment
                    ? t('Archived version')
                    : t('Draft version')}
              </Box>
              <Box className='form-view__cell form-view__cell--action-buttons'>
                <FormLandingActions
                  asset={asset}
                  canEdit={userCanEdit}
                  isLoggedIn={isLoggedIn}
                  canRemoveSharedProject={userCanRemoveSharedProject(asset)}
                  onRemoveSharedProject={() => removeSharedProject(asset)}
                  onClone={cloneAsset}
                />
              </Box>
            </Box>
            <Box className='form-view__cell form-view__cell--box'>
              {isFormRedeploymentNeeded(asset) && <FormLandingRedeploymentAlert />}

              <FormLandingInfo
                asset={asset}
                canEdit={userCanEdit}
                isCurrentVersionDeployed={isCurrentVersionDeployed(asset)}
                isRedeployDisabled={assetQuery.isFetching}
                onDeploy={() => deployAsset(asset)}
                onUnarchive={callUnarchiveAsset}
              />
              <FormLandingLanguages asset={asset} canEdit={userCanEdit} onManageLanguages={showLanguagesModal} />
            </Box>
          </Box>
          {asset.deployed_versions.count > 0 && (
            <FormLandingHistory asset={asset} onClone={(versionUid) => cloneAsset(AssetTypeName.survey, versionUid)} />
          )}
          {asset.deployed_versions.count > 0 && asset.deployment__active && isLoggedIn && (
            <FormLandingCollectData asset={asset} canEdit={userCanEdit} />
          )}
        </Box>
      </DocumentTitle>
      {prompt?.type === 'unarchive' && (
        <FormLandingUnarchivePrompt
          onClose={() => setPrompt(null)}
          onConfirm={confirmUnarchive}
          isPending={deploymentUpdateMutation.isPending}
        />
      )}
      {prompt?.type === 'clone' && (
        <FormLandingClonePrompt
          assetType={prompt.assetType}
          cloneName={cloneName}
          onCloneNameChange={setCloneName}
          onClose={() => setPrompt(null)}
          onSubmit={submitClone}
          isPending={createAssetMutation.isPending}
        />
      )}

      <ModalNew centered={false} opened={errorModal.opened} title={t('Unable to deploy')} onClose={closeErrorModal}>
        <Stack>
          {errorModal.content}
          <Group justify='flex-end'>
            <ButtonNew onClick={closeErrorModal}>{t('Ok')}</ButtonNew>
          </Group>
        </Stack>
      </ModalNew>
    </>
  )
}
