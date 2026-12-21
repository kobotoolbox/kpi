export type AssetsBulkAction = 'archive' | 'delete' | 'unarchive'

export interface AssetsBulkResponse {
  detail: string
}

export interface BulkDeleteModalProps {
  assetUids: string[]
  modalId: string
  onRequestClose: () => void
}

export interface BulkArchiveModalProps {
  assetUids: string[]
  modalId: string
  onRequestClose: () => void
  action: AssetsBulkAction
  // Already translated
  confirmLabel: string
  // Already translated
  cancelLabel: string
  // Already translated
  message: string
}
