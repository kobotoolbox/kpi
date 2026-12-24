import './accountSettings.scss'

import React from 'react'

import { observer } from 'mobx-react'
import DocumentTitle from 'react-document-title'
import bem, { makeBem } from '#/bem'
import Avatar from '#/components/common/avatar'
import Button from '#/components/common/button'
import { withRouter } from '#/router/legacy'
import type { WithRouterProps } from '#/router/legacy'
import profileStore from '#/stores/profile'
import styles from './changePasswordRoute.module.scss'
import { ACCOUNT_ROUTES } from './routes.constants'
import UpdatePasswordForm from './security/password/updatePasswordForm.component'

bem.AccountSettings = makeBem(null, 'account-settings')
bem.AccountSettings__left = makeBem(bem.AccountSettings, 'left')
bem.AccountSettings__right = makeBem(bem.AccountSettings, 'right')
bem.AccountSettings__item = makeBem(bem.FormModal, 'item')
bem.AccountSettings__actions = makeBem(bem.AccountSettings, 'actions')

const ChangePasswordRoute = class ChangePassword extends React.Component<WithRouterProps> {
  // Not Back: the page before can be the login screen, which sends a signed-in user straight here again
  goToSecurity() {
    this.props.router.navigate(ACCOUNT_ROUTES.SECURITY)
  }

  render() {
    if (!profileStore.isLoggedIn) {
      return null
    }

    const accountName = profileStore.currentAccount.username

    return (
      <DocumentTitle title={`${accountName} | KoboToolbox`}>
        <bem.AccountSettings>
          <bem.AccountSettings__actions>
            <Button type='text' size='l' startIcon='close' onClick={this.goToSecurity.bind(this)} />
          </bem.AccountSettings__actions>

          <bem.AccountSettings__item m='column'>
            <bem.AccountSettings__item m='username'>
              <Avatar size='m' username={accountName} isUsernameVisible />
            </bem.AccountSettings__item>

            <div className={styles.fieldsWrapper}>
              <UpdatePasswordForm onSuccess={this.goToSecurity.bind(this)} />
            </div>
          </bem.AccountSettings__item>
        </bem.AccountSettings>
      </DocumentTitle>
    )
  }
}

export default observer(withRouter(ChangePasswordRoute))
