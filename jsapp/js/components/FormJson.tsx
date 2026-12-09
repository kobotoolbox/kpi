import React from 'react'

import { useParams } from 'react-router-dom'
import { useAssetQuery } from '#/api/useAssetQuery'
import bem from '#/bem'

export default function FormJson() {
  const { data: asset } = useAssetQuery(useParams().uid)

  return (
    <bem.FormView m='ui-panel'>
      <pre>
        <code>{JSON.stringify(asset?.content, null, 4)}</code>
      </pre>
    </bem.FormView>
  )
}
