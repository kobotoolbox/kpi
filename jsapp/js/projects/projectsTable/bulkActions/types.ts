export type AssetsBulkAction = 'archive' | 'delete' | 'unarchive'

export interface AssetsBulkResponse {
  detail: string
}

export interface BulkModalBaseProps {
  assetUids: string[]
  modalId: string
  onRequestClose: () => void
}

export interface BulkActionModalProps extends BulkModalBaseProps {
  action: Extract<AssetsBulkAction, 'archive' | 'unarchive'>
  // Already translated
  confirmLabel: string
  // Already translated
  cancelLabel: string
  // Already translated
  message: string
}
