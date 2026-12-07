import React from 'react'

import { Toaster } from 'react-hot-toast'
import { KOBO_COLORS } from '#/theme/kobo/colors'

export default function ToasterConfig() {
  // Default position of all notifications, page specific ones can be overwritten
  return (
    <Toaster
      toastOptions={{
        // Toasts are dark, so icons use the dark-mode text steps (`400`).
        style: {
          borderRadius: '6px',
          padding: '16px',
          background: KOBO_COLORS.gray[9],
          color: '#fff',
          maxHeight: '90vh',
          overflow: 'hidden',
        },
        success: {
          iconTheme: {
            primary: KOBO_COLORS.green[4],
            secondary: KOBO_COLORS.gray[9],
          },
        },
        error: {
          iconTheme: {
            primary: KOBO_COLORS.red[4],
            secondary: KOBO_COLORS.gray[9],
          },
        },
        loading: {
          iconTheme: {
            primary: KOBO_COLORS.gray[4],
            secondary: KOBO_COLORS.gray[9],
          },
        },
        duration: 5000, // 5 seconds
      }}
    />
  )
}
