import React from 'react'

import { Toaster } from 'react-hot-toast'
import { KOBO_COLORS } from '#/theme/kobo/colors'

// Icon glyphs (`secondary`) use the toast background, so they look cut out.
const TOAST_BG = KOBO_COLORS.gray[9]

export default function ToasterConfig() {
  // Default position of all notifications, page specific ones can be overwritten
  return (
    <Toaster
      toastOptions={{
        style: {
          borderRadius: '6px',
          padding: '16px',
          background: TOAST_BG,
          color: '#fff',
          maxHeight: '90vh',
          overflow: 'hidden',
        },
        // Dark toasts, so icons use the dark-mode `400` steps.
        success: {
          iconTheme: {
            primary: KOBO_COLORS.green[4],
            secondary: TOAST_BG,
          },
        },
        error: {
          iconTheme: {
            primary: KOBO_COLORS.red[4],
            secondary: TOAST_BG,
          },
        },
        loading: {
          iconTheme: {
            primary: KOBO_COLORS.gray[4],
            secondary: TOAST_BG,
          },
        },
        duration: 5000, // 5 seconds
      }}
    />
  )
}
