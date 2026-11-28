export type EventStatus = 'draft' | 'active' | 'closed'

export interface EventRecord {
  id: number
  name: string
  description: string | null
  status: EventStatus
  redemption_deadline: string
  pickup_location: string
  pickup_instructions: string
  budget: number
  winner_count: number
  redemption_count: number
  created_at: string
  updated_at: string
}

export interface EventWrite {
  name: string
  description: string | null
  status: EventStatus
  redemption_deadline: string
  pickup_location: string
  pickup_instructions: string
  budget: number
}

export interface PrizeRecord {
  id: number
  name: string
  image: string
  jd_url: string | null
  real_value: number
  purchase_value: number
  redeem_value: number
  stock: number
  description: string | null
  tag: string | null
  is_active: boolean
  /** 仅由心愿自动生成的奖品有值，指向来源兑换单 */
  origin_redemption_id: number | null
  created_at: string
  updated_at: string
}

export interface PrizeWrite {
  name: string
  image: string
  jd_url: string | null
  real_value: number
  purchase_value: number
  redeem_value: number
  stock: number
  description: string | null
  tag: string | null
  is_active: boolean
}

export interface PrizeSummary {
  total_prizes: number
  backorder_units: number
  total_purchase_value: number
  claimed_purchase_value: number
  reimbursed_value: number
}

export interface EventPrizeSummary {
  total_purchase_value: number
  claimed_purchase_value: number
  budget: number
}

export interface PrizeBatchIds {
  ids: number[]
}

export interface PrizeBatchTag extends PrizeBatchIds {
  tag: string | null
}

export interface PrizeBatchStock extends PrizeBatchIds {
  mode: 'delta' | 'set'
  value: number
}

export interface PrizeBatchDeleteResult {
  deleted: number
  skipped: Array<{ id: number; name: string }>
}

export interface ImportError {
  row: number
  field: string
  message: string
}

export interface PrizeImportPreview {
  valid: boolean
  rows: Array<Record<string, string | number>>
  errors: ImportError[]
  count?: number
}

export interface WinnerRecord {
  id: number
  external_id: string | null
  name: string
  email: string
  award_name: string | null
  quota: number
  code: string
  code_status: 'issued' | 'redeemed' | 'disabled'
  certificate_count: number
  email_notification_status: string
  webhook_notification_status: string
  created_at: string
}

export interface WinnerCertificateRecord {
  id: number
  title: string
  filename: string
  byte_size: number
  created_at: string
}

export interface CertificateBatchResult {
  total: number
  uploaded: Array<{
    filename: string
    winner_id: number
    winner_name: string
    certificate: WinnerCertificateRecord
  }>
  skipped: Array<{ filename: string; reason: string }>
}

export interface PublicCertificateList {
  winner: { name: string; email: string; award_name: string | null }
  /** 兑换码仍可兑换奖品（issued + 比赛进行中 + 未过截止时间）时为 true */
  redeem_available: boolean
  certificates: WinnerCertificateRecord[]
}

export interface WinnerCreate {
  external_id: string | null
  name: string
  email: string
  award_name: string | null
  quota: number
}

export type NotificationChannel = 'email' | 'webhook' | 'email_poster'

export interface WinnerImportPreviewRow {
  external_id: string | null
  name: string
  email: string
  quota: number
  award_name?: string | null
  /** 仅 ZIP 包导入：该行关联的证书 PDF 文件名 */
  certificate_filenames?: string[]
  certificate_match?: 'explicit' | 'auto' | null
  [key: string]: unknown
}

export interface WinnerImportPreview {
  valid: boolean
  rows: WinnerImportPreviewRow[]
  errors: ImportError[]
  count: number
  quota_total: number
  /** 仅 ZIP 包导入时存在：包内证书 PDF 概况 */
  package?: { pdf_count: number; unmatched_pdfs: string[] }
}

export interface WinnerImportConfirmResult {
  imported: number
  certificates_uploaded: number
  certificates_skipped: string[]
}

export interface WinnerBatchResult {
  updated: number
  skipped: Array<{ id: number; name: string | null; reason: string }>
}

export interface RedemptionContext {
  event: {
    id: number
    name: string
    description: string | null
    redemption_deadline: string
    pickup_location: string
    pickup_instructions: string
  }
  winner: { name: string; email: string }
  quota: number
  /** 该获奖人已上传的证书数量，用于在兑换页提示下载 */
  certificate_count: number
}

export interface PublicPrize {
  id: number
  name: string
  image: string
  jd_url: string | null
  purchase_value: number
  redeem_value: number
  description: string | null
  tag: string | null
}

export interface RedemptionSuccess {
  id: number
  order_no: string
  status: 'submitted'
  total_redeem_value: number
  unused_quota: number
  custom_name: string | null
  pickup_location: string
  pickup_instructions: string
}

export type AdminRedemptionStatus = 'submitted' | 'procuring' | 'ready' | 'picked_up' | 'cancelled'

export interface AdminRedemption {
  id: number
  order_no: string
  status: AdminRedemptionStatus
  winner_name: string
  winner_email: string
  contact_name: string
  contact_phone: string
  note: string | null
  custom_name: string | null
  custom_url: string | null
  custom_note: string | null
  custom_price: number | null
  items_summary: string
  total_redeem_value: number
  quota: number
  unused_quota: number
  pickup_location: string
  pickup_instructions: string
  created_at: string
  picked_up_at: string | null
  cancelled_at: string | null
  /** 领奖签名（裁剪后的 PNG data URL），仅已签字领奖的兑换单有值 */
  signature?: string | null
  /** 心愿已生成的奖品（无值表示尚未生成，可在采购页补建） */
  generated_prize_id?: number | null
  generated_prize_name?: string | null
  items?: Array<{
    id: number
    prize_id: number
    prize_name: string
    prize_image: string
    real_value: number
    purchase_value: number
    redeem_value: number
    quantity: number
    line_redeem_value: number
  }>
}

export interface ClaimLookup {
  code: string
  winner: { name: string; email: string; award_name: string | null }
  redemption: AdminRedemption | null
  claimable: boolean
  reason: string | null
}

export interface NotificationTemplateRecord {
  event_type: string
  text_template: string
  html_template: string | null
  allowed_variables: string[]
  updated_at: string
}

export interface NotificationRoutingRecord {
  event_type: string
  smtp_winner: boolean
  smtp_operations: boolean
  email_poster_winner: boolean
  email_poster_operations: boolean
  webhook: boolean
}

export interface NotificationJobRecord {
  id: number
  event_type: string
  channel: 'email' | 'webhook' | 'email_poster'
  destination: string
  text_rendered: string
  html_rendered: string | null
  status: 'pending' | 'sending' | 'retrying' | 'sent' | 'failed'
  attempt_count: number
  next_attempt_at: string | null
  last_error: string | null
  sent_at: string | null
  created_at: string
}

// Purchase Order types
export type PurchaseOrderStatus = 'draft' | 'reimbursed' | 'cancelled'
export type PurchaseAttachmentKind = 'transaction_screenshot' | 'invoice_pdf'

export interface PurchaseOrderRecord {
  id: number
  order_no: string
  title: string
  note: string | null
  status: PurchaseOrderStatus
  total_value: number
  items_summary: string
  item_count: number
  attachment_count: number
  created_at: string
  reimbursed_at: string | null
  cancelled_at: string | null
  items?: Array<{
    id: number
    prize_id: number
    prize_name: string
    unit_value: number
    quantity: number
    line_value: number
  }>
  attachments?: Array<{
    id: number
    kind: PurchaseAttachmentKind
    filename: string
    byte_size: number
    created_at: string
  }>
}

export interface PurchaseOrderItemWrite {
  prize_id: number
  quantity: number
}

export interface PurchaseOrderWrite {
  title: string
  note: string | null
  /** 采购总金额（分），以管理员填写为准 */
  total_value: number
  items: PurchaseOrderItemWrite[]
}
