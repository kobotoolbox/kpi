import React from 'react'

import { NavLink } from 'react-router-dom'
import { type LimitedCount, formatCount } from '#/api/limitedCount'
import bem from '#/bem'
import Button from '#/components/common/button'
import profileStore from '#/stores/profile'
import { openLibraryNewItemModal } from '../modalForms/openLibraryNewItemModal'
import myLibraryStore from './myLibraryStore'

interface LibrarySidebarState {
  myLibraryCount: LimitedCount | null
  isLoading: boolean
}

/**
 * Displays "NEW" button (for adding a Library item) and two navigation links
 * pointing to "My Library" and "Public Collections".
 */
export default class LibrarySidebar extends React.Component<{}, LibrarySidebarState> {
  state: LibrarySidebarState = {
    myLibraryCount: 0,
    isLoading: true,
  }

  componentDidMount() {
    myLibraryStore.listen(this.myLibraryStoreChanged.bind(this), this)
    this.setState({
      isLoading: false,
      myLibraryCount: myLibraryStore.getCurrentUserTotalAssets(),
    })
  }

  myLibraryStoreChanged() {
    this.setState({
      isLoading: false,
      myLibraryCount: myLibraryStore.getCurrentUserTotalAssets(),
    })
  }

  showLibraryNewModal(evt: React.TouchEvent<HTMLButtonElement>) {
    evt.preventDefault()
    openLibraryNewItemModal()
  }

  render() {
    let sidebarModifier = ''
    if (this.state.isLoading) {
      sidebarModifier = 'loading'
    }

    return (
      <>
        <Button
          type='primary'
          size='l'
          isFullWidth
          isUpperCase
          isDisabled={!profileStore.isLoggedIn}
          onClick={this.showLibraryNewModal.bind(this)}
          label={t('new')}
        />

        <bem.FormSidebar m={sidebarModifier}>
          <NavLink className='form-sidebar__navlink' to='/library/my-library'>
            {({ isActive }) => (
              <bem.FormSidebar__label m={{ selected: isActive }}>
                <i className='k-icon k-icon-library' />
                <bem.FormSidebar__labelText>{t('My Library')}</bem.FormSidebar__labelText>
                <bem.FormSidebar__labelCount>
                  {this.state.myLibraryCount !== null &&
                    this.state.myLibraryCount !== 'unknown' &&
                    formatCount(this.state.myLibraryCount)}
                </bem.FormSidebar__labelCount>
              </bem.FormSidebar__label>
            )}
          </NavLink>

          <NavLink className='form-sidebar__navlink' to='/library/public-collections'>
            {({ isActive }) => (
              <bem.FormSidebar__label m={{ selected: isActive }}>
                <i className='k-icon k-icon-library-public' />
                <bem.FormSidebar__labelText>{t('Public Collections')}</bem.FormSidebar__labelText>
              </bem.FormSidebar__label>
            )}
          </NavLink>
        </bem.FormSidebar>
      </>
    )
  }
}
