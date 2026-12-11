import React from 'react'
import { useParams } from 'react-router-dom'
import { type WithRouterProps, withRouter } from '#/router/legacy'
import { ROUTES } from '#/router/routerConstants'
import EditableForm from '../editorMixins/EditableForm'

/**
 * These are the components that are used for Form Builder routes.
 */

export function FormPage() {
  return <EditableForm isNewAsset={false} assetUid={useParams().uid} backRoute={ROUTES.FORMS} />
}

class LibraryAssetEditorComponent extends React.Component<WithRouterProps & { params: { uid?: string } }> {
  render() {
    let isNewAsset = true
    if (this.props.router.path === ROUTES.EDIT_LIBRARY_ITEM) {
      isNewAsset = false
    }

    let parentAssetUid: string | undefined
    if (this.props.router.path === ROUTES.NEW_LIBRARY_CHILD) {
      parentAssetUid = this.props.params.uid
    }

    let backRoute: string | null = ROUTES.LIBRARY
    if (this.props.router.path === ROUTES.NEW_LIBRARY_CHILD && this.props.params.uid) {
      backRoute = ROUTES.LIBRARY_ITEM.replace(':uid', this.props.params.uid)
    } else if (this.props.router.searchParams.get('back')) {
      backRoute = this.props.router.searchParams.get('back')
    }

    return (
      <EditableForm
        isNewAsset={isNewAsset}
        assetUid={this.props.params.uid}
        backRoute={backRoute}
        parentAssetUid={parentAssetUid}
      />
    )
  }
}

export const LibraryAssetEditor = withRouter(LibraryAssetEditorComponent)
