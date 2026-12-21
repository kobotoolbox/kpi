export type AssetsBulkAction = 'archive' | 'delete' | 'unarchive'
export interface AssetsBulkResponse {
  detail: string
}

export interface BulkModalProps {
  assetUids: string[]
  modalId: string
  onRequestClose: () => void
}
