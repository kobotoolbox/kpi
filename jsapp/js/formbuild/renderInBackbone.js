import React from 'react'

import { MantineProvider } from '@mantine/core'
import { List, Map, OrderedMap } from 'immutable'
import { sortBy } from 'lodash-es'
import { createRoot } from 'react-dom/client'
import { cssVariablesResolverKobo, themeKobo } from '#/theme'
import { recordKeys } from '#/utils'
import KoboMatrix from './containers/KoboMatrix'

/*
Initially, this KoboMatrixRow class will be an intermediary between
the react interface and the backbone `model.row` code.
*/
class KoboMatrixRow {
  constructor(model) {
    const obj2 = {}
    const _o = model
    obj2.label = _o.getValue('label')
    const choices = []

    recordKeys(_o.items).forEach((key) => {
      if (_o.items[key] && _o.items[key].options) {
        const listChoices = _o.items[key].options.map((item) => {
          item.attributes.list_name = key
          return item.attributes
        })
        // Choices without `order` (e.g. from an imported XLSForm) are already in the right order, and precede the ones
        // that were added to them in `KoboMatrix`.
        choices.push(...sortBy(listChoices, (choice) => Number.parseInt(choice.order) || 0))
      }
    })

    obj2.cols = _o._kobomatrix_cols().map((item) => {
      const _type = item.get('type').get('typeId')
      const attrs = Object.assign(item.toJSON(), {
        type: _type,
      })
      const { $kuid } = attrs
      obj2[$kuid] = attrs
      return $kuid
    })

    const _b = _o.toJSON()
    this.kobomatrix_list = _b['kobo--matrix_list']
    const colKuids = obj2.cols
    const colEntries = colKuids.map((kuid) => [kuid, Map(obj2[kuid])])
    this.data = Map({
      ...Object.fromEntries(colEntries),
      label: obj2.label,
      cols: List(colKuids),
    })
    // `Map` doesn't keep the insertion order of more than 8 entries, and choices are saved in the order they have here.
    this.data = this.data.set(
      'choices',
      OrderedMap(choices.map((choice, index) => [choice.$kuid, Map({ ...choice, order: index + 1 })])),
    )
    this.kuid = _b.$kuid
  }
}

export function renderKobomatrix(view, el) {
  const model = new KoboMatrixRow(view.model)
  const root = createRoot(el.get(0))
  // This is a detached React root, so the app's `MantineProvider` (in
  // `app.jsx`) is not an ancestor and Mantine components here
  // would find no theme in context. CSS variables are skipped because the app
  // root already writes the same ones to `:root`.
  root.render(
    <MantineProvider theme={themeKobo} cssVariablesResolver={cssVariablesResolverKobo} withCssVariables={false}>
      <KoboMatrix model={model} />
    </MantineProvider>,
  )
  // TODO: should this root be unmounted at some point?
  // https://react.dev/reference/react-dom/client/createRoot#root-unmount
  // Maybe instantiate the root in KoboMatrixView, then unmount it when
  // KoboMatrixView is disposed.
}
