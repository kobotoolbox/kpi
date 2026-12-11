import React from 'react'

import { observer } from 'mobx-react'
import autoBind from 'react-autobind'
import { RouterProvider } from 'react-router-dom'
import { actions } from '#/actions'
import LoadingSpinner from '#/components/common/loadingSpinner'
import permConfig from '#/components/permissions/permConfig'
import profileStore from '#/stores/profile'
import AuthCheckFailed from './AuthCheckFailed'
import router from './router'

const AllRoutes = class AllRoutes extends React.Component {
  constructor(props) {
    super(props)
    this.state = {
      isPermsConfigReady: permConfig.isReady(),
    }
    autoBind(this)
  }

  componentDidMount() {
    actions.permissions.getConfig.completed.listen(this.onGetConfigCompleted.bind(this))
    actions.permissions.getConfig()
  }

  onGetConfigCompleted(response) {
    permConfig.setPermissions(response.results)
    this.setState({ isPermsConfigReady: permConfig.isReady() })
  }

  render() {
    // The check failed, so there is no telling who this is
    if (profileStore.isAuthStateCheckFailed) {
      return <AuthCheckFailed />
    }

    // This is the place that stops any app rendering until all necessary
    // backend calls are done.
    if (!this.state.isPermsConfigReady || !profileStore.isAuthStateKnown) {
      return <LoadingSpinner />
    }

    return <RouterProvider router={router} />
  }
}

export default observer(AllRoutes)
