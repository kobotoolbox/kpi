import React from 'react'

import bem from '#/bem'
import type { AssetResponse } from '#/dataInterface'

interface FormJsonProps {
  /** Passed in by `PermProtectedRoute`. */
  asset: AssetResponse
}

export default function FormJson({ asset }: FormJsonProps) {
  return (
    <bem.FormView m='ui-panel'>
      <pre>
        <code>{JSON.stringify(asset.content, null, 4)}</code>
      </pre>
    </bem.FormView>
  )
}
