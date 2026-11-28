<script setup lang="ts">
import { push } from 'notivue'
import { computed, inject, reactive, ref } from 'vue'

import { api, downloadAdmin } from '@/api/client'
import type {
  CertificateBatchResult,
  NotificationChannel,
  WinnerBatchResult,
  WinnerCertificateRecord,
  WinnerCreate,
  WinnerImportConfirmResult,
  WinnerImportPreview,
  WinnerRecord,
} from '@/api/types'
import { eventTabContextKey } from '@/components/event/eventContext'
import { exportFilename } from '@/utils/filename'

const context = inject(eventTabContextKey)!
const { eventId, event, winners, busy, load } = context

const winnerImportFile = ref<File | null>(null)
const winnerImportPreview = ref<WinnerImportPreview | null>(null)
const notifyingWinner = ref<WinnerRecord | null>(null)
const notificationChannels = ref<NotificationChannel[]>(['email'])
const showWinnerForm = ref(false)
const winnerForm = reactive<WinnerCreate>({
  external_id: '',
  name: '',
  email: '',
  award_name: null,
  quota: 1,
})

function showError(caught: unknown, fallback: string) {
  push.error(caught instanceof Error ? caught.message : fallback)
}

async function validateWinnerImport(file: File | undefined) {
  if (!file) return
  winnerImportFile.value = file
  winnerImportPreview.value = null
  const data = new FormData()
  data.append('file', file)
  try {
    winnerImportPreview.value = await api<WinnerImportPreview>(`/api/admin/events/${eventId}/winners/import/validate`, {
      method: 'POST',
      body: data,
    })
  } catch (caught) {
    showError(caught, '校验失败')
  }
}

async function confirmWinnerImport() {
  if (!winnerImportFile.value || !winnerImportPreview.value?.valid) return
  const data = new FormData()
  data.append('file', winnerImportFile.value)
  busy.value = true
  try {
    const result = await api<WinnerImportConfirmResult>(
      `/api/admin/events/${eventId}/winners/import/confirm`,
      {
        method: 'POST',
        body: data,
      },
    )
    let message = `已导入 ${result.imported} 名获奖人并生成兑换码`
    if (result.certificates_uploaded > 0) {
      message += `，同时上传 ${result.certificates_uploaded} 份证书`
      if (result.certificates_skipped.length > 0) {
        message += `（${result.certificates_skipped.length} 个 PDF 未匹配被跳过）`
      }
    }
    push.success(message)
    winnerImportFile.value = null
    winnerImportPreview.value = null
    await load()
  } catch (caught) {
    showError(caught, '导入失败')
  } finally {
    busy.value = false
  }
}

function openWinnerForm() {
  Object.assign(winnerForm, { external_id: '', name: '', email: '', award_name: null, quota: 1 })
  showWinnerForm.value = true
}

async function saveWinner() {
  const payload: WinnerCreate = {
    external_id: (winnerForm.external_id ?? '').trim() || null,
    name: winnerForm.name.trim(),
    email: winnerForm.email.trim(),
    award_name: (winnerForm.award_name ?? '').trim() || null,
    quota: Number(winnerForm.quota),
  }
  busy.value = true
  try {
    await api(`/api/admin/events/${eventId}/winners`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
    push.success('已添加获奖人并生成兑换码')
    showWinnerForm.value = false
    await load()
  } catch (caught) {
    showError(caught, '添加失败')
  } finally {
    busy.value = false
  }
}

async function copyCode(code: string) {
  await navigator.clipboard.writeText(code)
  push.success('兑换码已复制')
}

function codeStatusLabel(status: WinnerRecord['code_status']) {
  return { issued: '可使用', redeemed: '已兑换', disabled: '已撤销' }[status]
}

function notificationStatusLabel(status: string) {
  return (
    {
      pending: '待发送',
      sending: '发送中',
      retrying: '重试中',
      sent: '已发送',
      failed: '发送失败',
    }[status] ?? status
  )
}

function openResend(winner: WinnerRecord) {
  notifyingWinner.value = winner
  notificationChannels.value = ['email']
}

async function resendNotification() {
  if (!notifyingWinner.value || notificationChannels.value.length === 0) return
  busy.value = true
  try {
    const result = await api<{ queued: number }>(
      `/api/admin/winners/${notifyingWinner.value.id}/notifications/resend`,
      {
        method: 'POST',
        body: JSON.stringify({ channels: notificationChannels.value }),
      },
    )
    push.success(`已创建 ${result.queued} 条通知任务`)
    notifyingWinner.value = null
    await load()
  } catch (caught) {
    showError(caught, '重新通知失败')
  } finally {
    busy.value = false
  }
}

async function adjustQuota(winner: WinnerRecord) {
  const value = window.prompt(`请输入 ${winner.name} 的新额度（0 表示仅下载证书）`, String(winner.quota))
  if (value === null) return
  const quota = Number(value)
  if (!Number.isInteger(quota) || quota < 0) {
    push.error('额度必须是大于等于 0 的整数')
    return
  }
  busy.value = true
  try {
    await api(`/api/admin/winners/${winner.id}/quota`, {
      method: 'PUT',
      body: JSON.stringify({ quota }),
    })
    push.success(`已将 ${winner.name} 的额度调整为 ${quota}`)
    await load()
  } catch (caught) {
    showError(caught, '调整额度失败')
  } finally {
    busy.value = false
  }
}

async function revokeCode(winner: WinnerRecord) {
  if (!window.confirm(`确认撤销 ${winner.name} 的兑换码 ${winner.code}？撤销后该码将无法兑换。`)) return
  busy.value = true
  try {
    await api(`/api/admin/winners/${winner.id}/code/revoke`, { method: 'POST' })
    push.success(`已撤销 ${winner.name} 的兑换码`)
    await load()
  } catch (caught) {
    showError(caught, '撤销兑换码失败')
  } finally {
    busy.value = false
  }
}

async function editAwardName(winner: WinnerRecord) {
  const value = window.prompt(`请输入 ${winner.name} 的奖项名称（留空清除）`, winner.award_name || '')
  if (value === null) return
  busy.value = true
  try {
    await api(`/api/admin/winners/${winner.id}/award`, {
      method: 'PUT',
      body: JSON.stringify({ award_name: value.trim() || null }),
    })
    push.success(`已更新 ${winner.name} 的奖项名称`)
    await load()
  } catch (caught) {
    showError(caught, '更新奖项名称失败')
  } finally {
    busy.value = false
  }
}

/* ---------------- 证书管理 ---------------- */
const certificatesWinner = ref<WinnerRecord | null>(null)
const certificates = ref<WinnerCertificateRecord[]>([])
const certificatesLoading = ref(false)
const certificateUploadTitle = ref('')

async function loadCertificates() {
  if (!certificatesWinner.value) return
  certificatesLoading.value = true
  try {
    certificates.value = await api<WinnerCertificateRecord[]>(
      `/api/admin/winners/${certificatesWinner.value.id}/certificates`,
    )
  } catch (caught) {
    showError(caught, '加载证书失败')
  } finally {
    certificatesLoading.value = false
  }
}

function openCertificates(winner: WinnerRecord) {
  certificatesWinner.value = winner
  certificates.value = []
  certificateUploadTitle.value = ''
  void loadCertificates()
}

async function uploadCertificates(files: FileList | null | undefined) {
  if (!certificatesWinner.value || !files || files.length === 0) return
  const pdfs = Array.from(files).filter((file) => file.size > 0)
  if (pdfs.length === 0) return
  busy.value = true
  try {
    let uploaded = 0
    for (const file of pdfs) {
      const data = new FormData()
      data.append('file', file)
      const title = certificateUploadTitle.value.trim()
      if (title) data.append('title', title)
      await api(`/api/admin/winners/${certificatesWinner.value.id}/certificates`, {
        method: 'POST',
        body: data,
      })
      uploaded += 1
    }
    push.success(`已上传 ${uploaded} 份证书`)
    certificateUploadTitle.value = ''
    await loadCertificates()
    await load()
  } catch (caught) {
    showError(caught, '证书上传失败')
  } finally {
    busy.value = false
  }
}

async function deleteCertificate(certificate: WinnerCertificateRecord) {
  if (!certificatesWinner.value) return
  if (!window.confirm(`确认删除证书「${certificate.title}」？删除后获奖人将无法再下载。`)) return
  busy.value = true
  try {
    await api(`/api/admin/winners/${certificatesWinner.value.id}/certificates/${certificate.id}`, {
      method: 'DELETE',
    })
    push.success('已删除证书')
    await loadCertificates()
    await load()
  } catch (caught) {
    showError(caught, '删除证书失败')
  } finally {
    busy.value = false
  }
}

function downloadCertificate(certificate: WinnerCertificateRecord) {
  if (!certificatesWinner.value) return
  void downloadAdmin(
    `/api/admin/winners/${certificatesWinner.value.id}/certificates/${certificate.id}/download`,
    certificate.filename,
  )
}

function formatSize(bytes: number) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

async function renameCertificate(certificate: WinnerCertificateRecord) {
  if (!certificatesWinner.value) return
  const value = window.prompt('请输入证书标题（用于展示，可随时修改）', certificate.title)
  if (value === null || value.trim() === certificate.title) return
  busy.value = true
  try {
    const updated = await api<WinnerCertificateRecord>(
      `/api/admin/winners/${certificatesWinner.value.id}/certificates/${certificate.id}`,
      { method: 'PUT', body: JSON.stringify({ title: value.trim() }) },
    )
    push.success(`已将证书标题改为「${updated.title}」`)
    await loadCertificates()
  } catch (caught) {
    showError(caught, '修改标题失败')
  } finally {
    busy.value = false
  }
}

/* ---------------- 批量上传（按文件名正则匹配获奖人） ---------------- */
// 与后端 extract_match_key / match_winner 保持同一规则：
// 文件名 stem → 正则首个参与匹配的捕获组（无捕获组取整体）→ 依次唯一匹配
// external_id → 姓名 → 邮箱 @ 前缀（忽略大小写），命中多个或零个视为未匹配。
const showBatchUpload = ref(false)
const batchPattern = ref('(.+)')
const batchFiles = ref<File[]>([])
const batchResult = ref<CertificateBatchResult | null>(null)

const batchRegex = computed<RegExp | null>(() => {
  try {
    return new RegExp(batchPattern.value.trim())
  } catch {
    return null
  }
})

const batchPreview = computed(() => {
  if (batchFiles.value.length === 0) return []
  const regex = batchRegex.value
  if (!regex) return []
  return batchFiles.value.map((file) => {
    const stem = file.name.replace(/\.[^.]+$/, '')
    const match = regex.exec(stem)
    const captured = match ? (match.slice(1).find((group) => group) ?? match[0]) : null
    const key = captured?.trim() || null
    let winner: WinnerRecord | null = null
    if (key) {
      const unique = (pred: (candidate: WinnerRecord) => boolean) => {
        const hits = winners.value.filter(pred)
        return hits.length === 1 ? hits[0]! : null
      }
      winner =
        unique((candidate) => (candidate.external_id ?? '') === key) ??
        unique((candidate) => candidate.name === key) ??
        unique(
          (candidate) =>
            (candidate.email.split('@')[0] ?? '').toLowerCase() === key!.toLowerCase(),
        )
    }
    return { file, key, winner }
  })
})

function openBatchUpload() {
  batchPattern.value = '(.+)'
  batchFiles.value = []
  batchResult.value = null
  showBatchUpload.value = true
}

function onBatchFilesChange(files: FileList | null | undefined) {
  batchFiles.value = files ? Array.from(files) : []
  batchResult.value = null
}

async function submitBatchUpload() {
  if (batchPreview.value.length === 0 || !batchRegex.value) return
  busy.value = true
  try {
    const data = new FormData()
    data.append('pattern', batchPattern.value.trim())
    for (const file of batchFiles.value) data.append('files', file)
    const result = await api<CertificateBatchResult>(
      `/api/admin/events/${eventId}/certificates/batch`,
      { method: 'POST', body: data },
    )
    batchResult.value = result
    if (result.uploaded.length > 0) push.success(`已上传 ${result.uploaded.length} 份证书`)
    if (result.skipped.length > 0) push.error(`${result.skipped.length} 个文件被跳过，详见明细`)
    if (result.uploaded.length === 0 && result.skipped.length === 0) push.error('没有文件被处理')
    await load()
  } catch (caught) {
    showError(caught, '批量上传失败')
  } finally {
    busy.value = false
  }
}

/* ---------------- 获奖人多选批量操作 ---------------- */
const selectedWinnerIds = ref<Set<number>>(new Set())
const allWinnersSelected = computed(
  () => winners.value.length > 0 && winners.value.every((winner) => selectedWinnerIds.value.has(winner.id)),
)
const selectedCount = computed(() => selectedWinnerIds.value.size)

function toggleWinner(winner: WinnerRecord) {
  const next = new Set(selectedWinnerIds.value)
  if (next.has(winner.id)) next.delete(winner.id)
  else next.add(winner.id)
  selectedWinnerIds.value = next
}

function toggleAllWinners() {
  selectedWinnerIds.value = allWinnersSelected.value
    ? new Set()
    : new Set(winners.value.map((winner) => winner.id))
}

async function runBatch(action: 'batch-revoke' | 'batch-quota' | 'batch-award', body: Record<string, unknown>, describe: (count: number) => string) {
  const ids = [...selectedWinnerIds.value]
  if (ids.length === 0) return
  busy.value = true
  try {
    const result = await api<WinnerBatchResult>(`/api/admin/events/${eventId}/winners/${action}`, {
      method: 'POST',
      body: JSON.stringify({ ids, ...body }),
    })
    let message = describe(result.updated)
    if (result.skipped.length > 0) message += `，${result.skipped.length} 人被跳过`
    push.success(message)
    selectedWinnerIds.value = new Set()
    await load()
  } catch (caught) {
    showError(caught, '批量操作失败')
  } finally {
    busy.value = false
  }
}

async function batchRevoke() {
  if (selectedCount.value === 0) return
  if (!window.confirm(`确认撤销 ${selectedCount.value} 名获奖人的兑换码？撤销后这些码将无法兑换。`)) return
  await runBatch('batch-revoke', {}, (count) => `已撤销 ${count} 个兑换码`)
}

async function batchQuota() {
  if (selectedCount.value === 0) return
  const value = window.prompt(`请输入 ${selectedCount.value} 名获奖人的新额度（0 表示仅下载证书）`, '0')
  if (value === null) return
  const quota = Number(value)
  if (!Number.isInteger(quota) || quota < 0) {
    push.error('额度必须是大于等于 0 的整数')
    return
  }
  await runBatch('batch-quota', { quota }, (count) => `已将 ${count} 人的额度调整为 ${quota}`)
}

async function batchAward() {
  if (selectedCount.value === 0) return
  const value = window.prompt(`请输入 ${selectedCount.value} 名获奖人的奖项名称（留空清除）`, '')
  if (value === null) return
  const awardName = value.trim() || null
  await runBatch('batch-award', { award_name: awardName }, (count) => `已更新 ${count} 人的奖项名称`)
}

/* ---------------- 批量重新通知 ---------------- */
const batchNotifyOpen = ref(false)
const batchNotifyChannels = ref<NotificationChannel[]>(['email'])

function openBatchNotify() {
  if (selectedCount.value === 0) return
  batchNotifyChannels.value = ['email']
  batchNotifyOpen.value = true
}

async function submitBatchNotify() {
  if (batchNotifyChannels.value.length === 0) return
  const ids = [...selectedWinnerIds.value]
  busy.value = true
  try {
    const result = await api<{ queued: number; skipped: WinnerBatchResult['skipped'] }>(
      `/api/admin/events/${eventId}/winners/batch-notify`,
      {
        method: 'POST',
        body: JSON.stringify({ ids, channels: batchNotifyChannels.value }),
      },
    )
    let message = `已创建 ${result.queued} 条通知任务`
    if (result.skipped.length > 0) message += `，${result.skipped.length} 人被跳过`
    push.success(message)
    batchNotifyOpen.value = false
    selectedWinnerIds.value = new Set()
    await load()
  } catch (caught) {
    showError(caught, '批量通知失败')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="mt-6">
    <div class="flex flex-wrap gap-2">
      <button
        class="btn-secondary"
        @click="
          downloadAdmin(
            `/api/admin/events/${eventId}/winners/import/template?format=csv`,
            exportFilename('获奖人导入模板', 'csv'),
          )
        "
      >
        CSV 模板
      </button>
      <button
        class="btn-secondary"
        @click="
          downloadAdmin(
            `/api/admin/events/${eventId}/winners/import/template?format=xlsx`,
            exportFilename('获奖人导入模板', 'xlsx'),
          )
        "
      >
        XLSX 模板
      </button>
      <button
        class="btn-secondary"
        @click="
          downloadAdmin(
            `/api/admin/events/${eventId}/winners/export?format=csv`,
            exportFilename('获奖人', 'csv', event?.name),
          )
        "
      >
        导出 CSV
      </button>
      <button
        class="btn-secondary"
        @click="
          downloadAdmin(
            `/api/admin/events/${eventId}/winners/export?format=xlsx`,
            exportFilename('获奖人', 'xlsx', event?.name),
          )
        "
      >
        导出 XLSX
      </button>
      <label class="btn-primary cursor-pointer"
        >导入获奖人 / 证书包<input
          class="hidden"
          type="file"
          accept=".csv,.xlsx,.zip"
          @change="validateWinnerImport(($event.target as HTMLInputElement).files?.[0])"
      /></label>
      <button class="btn-secondary" @click="openWinnerForm()">添加获奖人</button>
      <button class="btn-secondary" @click="openBatchUpload()">批量上传证书</button>
    </div>
    <div v-if="winnerImportPreview" class="card mt-4">
      <h3 class="font-semibold">
        导入预览 · {{ winnerImportPreview.count }} 人 · quota 合计
        {{ winnerImportPreview.quota_total }}
        <template v-if="winnerImportPreview.package">
          · 压缩包含 {{ winnerImportPreview.package.pdf_count }} 个证书 PDF</template
        >
      </h3>
      <p
        v-if="winnerImportPreview.package?.unmatched_pdfs.length"
        class="mt-2 text-sm text-amber-600 dark:text-amber-400"
      >
        {{ winnerImportPreview.package.unmatched_pdfs.length }} 个 PDF 未匹配到获奖人，将被跳过：{{
          winnerImportPreview.package.unmatched_pdfs.join('、')
        }}
      </p>
      <ul v-if="winnerImportPreview.errors.length" class="mt-3 space-y-1 text-sm text-red-700 dark:text-red-300">
        <li v-for="issue in winnerImportPreview.errors" :key="`${issue.row}-${issue.field}-${issue.message}`">
          第 {{ issue.row }} 行 · {{ issue.field }}：{{ issue.message }}
        </li>
      </ul>
      <div class="mt-4 max-h-48 overflow-auto">
        <table class="w-full text-left text-sm">
          <thead class="text-slate-600 dark:text-slate-300">
            <tr>
              <th class="p-2">external_id</th>
              <th class="p-2">姓名</th>
              <th class="p-2">邮箱</th>
              <th class="p-2">quota</th>
              <th class="p-2">证书</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(row, index) in winnerImportPreview.rows"
              :key="index"
              class="border-t border-slate-200 dark:border-slate-700"
            >
              <td class="p-2">{{ row.external_id || '—' }}</td>
              <td class="p-2">{{ row.name }}</td>
              <td class="p-2">{{ row.email }}</td>
              <td class="p-2">{{ row.quota }}</td>
              <td class="p-2">
                <span
                  v-if="row.certificate_filenames?.length"
                  class="text-emerald-600 dark:text-emerald-400"
                  >{{ row.certificate_filenames.join('、') }}</span
                >
                <span v-else class="text-slate-400">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <button class="btn-primary mt-4" :disabled="!winnerImportPreview.valid || busy" @click="confirmWinnerImport">
        确认全部导入并发码
      </button>
    </div>
    <div
      v-if="selectedCount > 0"
      class="card sticky top-16 z-10 mt-4 flex flex-wrap items-center gap-3 border-blue-200 dark:border-blue-900/60"
    >
      <strong class="text-sm">已选 {{ selectedCount }} 人</strong>
      <button class="btn-secondary px-3 py-1.5 text-sm" :disabled="busy" @click="batchAward">
        批量设置奖项
      </button>
      <button class="btn-secondary px-3 py-1.5 text-sm" :disabled="busy" @click="batchQuota">
        批量调整额度
      </button>
      <button class="btn-secondary px-3 py-1.5 text-sm" :disabled="busy" @click="openBatchNotify">
        批量重新通知
      </button>
      <button
        class="rounded-lg border border-red-200 px-3 py-1.5 text-sm font-medium text-red-600 transition hover:bg-red-50 disabled:text-slate-300 dark:border-red-900/60 dark:text-red-300 dark:hover:bg-red-950/40"
        :disabled="busy"
        @click="batchRevoke"
      >
        批量撤销兑换码
      </button>
      <button class="text-sm text-slate-500 hover:underline dark:text-slate-400" @click="selectedWinnerIds = new Set()">
        取消选择
      </button>
    </div>
    <div class="mt-5 overflow-auto rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
      <table class="w-full min-w-[1340px] text-left text-sm">
        <thead class="bg-slate-50 text-slate-600 dark:bg-slate-800/60 dark:text-slate-300">
          <tr>
            <th class="w-10 p-4">
              <input
                type="checkbox"
                :checked="allWinnersSelected"
                aria-label="全选获奖人"
                @change="toggleAllWinners"
              />
            </th>
            <th class="p-4">姓名</th>
            <th class="p-4">邮箱</th>
            <th class="p-4">奖项</th>
            <th class="p-4">额度</th>
            <th class="p-4">兑换码</th>
            <th class="p-4">码状态</th>
            <th class="p-4">证书</th>
            <th class="p-4">邮件</th>
            <th class="p-4">Webhook</th>
            <th class="p-4 text-right">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="winner in winners" :key="winner.id" class="border-t">
            <td class="p-4">
              <input
                type="checkbox"
                :checked="selectedWinnerIds.has(winner.id)"
                :aria-label="`选择 ${winner.name}`"
                @change="toggleWinner(winner)"
              />
            </td>
            <td class="p-4 font-medium">{{ winner.name }}</td>
            <td class="p-4">{{ winner.email }}</td>
            <td class="p-4">
              <span
                v-if="winner.award_name"
                class="rounded bg-blue-50 px-2 py-1 text-sm text-blue-700 dark:bg-blue-950/40 dark:text-blue-300"
              >
                {{ winner.award_name }}
              </span>
              <span v-else class="text-slate-400">—</span>
            </td>
            <td class="p-4">{{ winner.quota }}</td>
            <td class="p-4">
              <button class="font-mono font-semibold text-blue-600 dark:text-blue-400" @click="copyCode(winner.code)">
                {{ winner.code }}
              </button>
            </td>
            <td class="p-4">{{ codeStatusLabel(winner.code_status) }}</td>
            <td class="p-4">
              <span
                v-if="winner.certificate_count > 0"
                class="rounded bg-emerald-50 px-2 py-1 text-sm text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300"
              >
                {{ winner.certificate_count }} 份
              </span>
              <span v-else class="text-slate-400">—</span>
            </td>
            <td class="p-4">
              {{ notificationStatusLabel(winner.email_notification_status) }}
            </td>
            <td class="p-4">
              {{ notificationStatusLabel(winner.webhook_notification_status) }}
            </td>
            <td class="whitespace-nowrap p-4 text-right">
              <button
                class="text-purple-600 dark:text-purple-400 disabled:text-slate-300"
                :disabled="busy"
                @click="editAwardName(winner)"
              >
                编辑奖项</button
              ><button
                class="ml-4 text-blue-600 dark:text-blue-400 disabled:text-slate-300"
                :disabled="winner.code_status !== 'issued' || busy"
                @click="openResend(winner)"
              >
                重新通知</button
              ><button
                class="ml-4 text-blue-600 dark:text-blue-400 disabled:text-slate-300"
                :disabled="winner.code_status !== 'issued' || busy"
                @click="adjustQuota(winner)"
              >
                调整额度</button
              ><button
                class="ml-4 text-emerald-600 dark:text-emerald-400 disabled:text-slate-300"
                :disabled="busy"
                @click="openCertificates(winner)"
              >
                证书</button
              ><button
                class="ml-4 text-red-600 dark:text-red-400 disabled:text-slate-300"
                :disabled="winner.code_status !== 'issued' || busy"
                @click="revokeCode(winner)"
              >
                撤销兑换码
              </button>
            </td>
          </tr>
          <tr v-if="winners.length === 0">
            <td colspan="11" class="p-10 text-center text-slate-500 dark:text-slate-400">
              暂无获奖人，请先下载模板并导入
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div
      v-if="showWinnerForm"
      class="fixed inset-0 z-20 grid place-items-center bg-slate-950/40 p-4"
      @click.self="showWinnerForm = false"
    >
      <form class="card w-full max-w-md" @submit.prevent="saveWinner">
        <div class="flex justify-between">
          <h2 class="text-xl font-bold">添加获奖人</h2>
          <button type="button" @click="showWinnerForm = false">关闭</button>
        </div>
        <div class="mt-5 grid gap-4">
          <label class="text-sm font-medium"
            >姓名<input v-model="winnerForm.name" class="field mt-1" maxlength="100" required
          /></label>
          <label class="text-sm font-medium"
            >邮箱<input v-model="winnerForm.email" class="field mt-1" type="email" maxlength="320" required
          /></label>
          <label class="text-sm font-medium"
            >奖项名称（选填）<input
              v-model="winnerForm.award_name"
              class="field mt-1"
              maxlength="200"
              placeholder="如 一等奖、最佳创意奖"
            /><span class="mt-1 block text-xs font-normal text-slate-500 dark:text-slate-400"
              >奖项名称会显示在兑换码发放邮件中</span
            ></label
          >
          <label class="text-sm font-medium"
            >额度<input v-model.number="winnerForm.quota" class="field mt-1" type="number" min="0" step="1" required
            /><span class="mt-1 block text-xs font-normal text-slate-500 dark:text-slate-400"
              >0 表示该获奖人仅下载证书，不参与兑换</span
            ></label
          >
          <label class="text-sm font-medium"
            >external_id（选填）<input v-model="winnerForm.external_id" class="field mt-1" maxlength="200" /><span
              class="mt-1 block text-xs font-normal text-slate-500 dark:text-slate-400"
              >留空则以邮箱作为去重标识</span
            ></label
          >
        </div>
        <button class="btn-primary mt-6 w-full" :disabled="busy">添加并发码</button>
      </form>
    </div>
    <div
      v-if="notifyingWinner"
      class="fixed inset-0 z-30 grid place-items-center bg-slate-950/40 p-4"
      @click.self="notifyingWinner = null"
    >
      <form class="card w-full max-w-md" @submit.prevent="resendNotification">
        <div class="flex items-center justify-between">
          <div>
            <h2 class="text-xl font-bold">重新发送兑换通知</h2>
            <p class="mt-1 text-sm text-slate-500 dark:text-slate-400">
              {{ notifyingWinner.name }} · {{ notifyingWinner.email }}
            </p>
          </div>
          <button type="button" @click="notifyingWinner = null">关闭</button>
        </div>
        <fieldset class="mt-5">
          <legend class="text-sm font-medium">选择通知渠道</legend>
          <div class="mt-3 grid gap-3 rounded-lg bg-slate-50 p-4 text-sm dark:bg-slate-800">
            <label class="flex items-center gap-2"
              ><input v-model="notificationChannels" type="checkbox" value="email" /> SMTP 邮件</label
            ><label class="flex items-center gap-2"
              ><input v-model="notificationChannels" type="checkbox" value="email_poster" /> Email Poster</label
            ><label class="flex items-center gap-2"
              ><input v-model="notificationChannels" type="checkbox" value="webhook" /> Webhook</label
            >
          </div>
        </fieldset>
        <button class="btn-primary mt-6 w-full" :disabled="busy || notificationChannels.length === 0">
          创建通知任务
        </button>
      </form>
    </div>

    <div
      v-if="batchNotifyOpen"
      class="fixed inset-0 z-30 grid place-items-center bg-slate-950/40 p-4"
      @click.self="batchNotifyOpen = false"
    >
      <form class="card w-full max-w-md" @submit.prevent="submitBatchNotify">
        <div class="flex items-center justify-between">
          <div>
            <h2 class="text-xl font-bold">批量重新通知</h2>
            <p class="mt-1 text-sm text-slate-500 dark:text-slate-400">
              将为已选 {{ selectedCount }} 名获奖人重新排队通知；已兑换或已撤销的码会跳过。
            </p>
          </div>
          <button type="button" @click="batchNotifyOpen = false">关闭</button>
        </div>
        <fieldset class="mt-5">
          <legend class="text-sm font-medium">选择通知渠道</legend>
          <div class="mt-3 grid gap-3 rounded-lg bg-slate-50 p-4 text-sm dark:bg-slate-800">
            <label class="flex items-center gap-2"
              ><input v-model="batchNotifyChannels" type="checkbox" value="email" /> SMTP 邮件</label
            ><label class="flex items-center gap-2"
              ><input v-model="batchNotifyChannels" type="checkbox" value="email_poster" /> Email Poster</label
            ><label class="flex items-center gap-2"
              ><input v-model="batchNotifyChannels" type="checkbox" value="webhook" /> Webhook</label
            >
          </div>
        </fieldset>
        <p class="mt-3 text-xs font-normal text-amber-600 dark:text-amber-400">
          确认渠道配置：这里的选择会直接创建发送任务，不受场景通知路由开关限制。
        </p>
        <button
          class="btn-primary mt-6 w-full"
          :disabled="busy || batchNotifyChannels.length === 0"
        >
          创建通知任务
        </button>
      </form>
    </div>

    <div
      v-if="showBatchUpload"
      class="fixed inset-0 z-30 grid place-items-center bg-slate-950/40 p-4"
      @click.self="showBatchUpload = false"
    >
      <div class="card max-h-[85vh] w-full max-w-2xl overflow-auto">
        <div class="flex items-start justify-between">
          <div>
            <h2 class="text-xl font-bold">批量上传证书</h2>
            <p class="mt-1 text-sm text-slate-500 dark:text-slate-400">
              按文件名正则匹配本比赛的获奖人，标题默认使用文件名，可稍后单独修改。
            </p>
          </div>
          <button type="button" @click="showBatchUpload = false">关闭</button>
        </div>
        <div class="mt-4 grid gap-3 rounded-lg bg-slate-50 p-4 dark:bg-slate-800">
          <label class="text-sm font-medium"
            >文件名匹配正则（首个捕获组作为获奖人标识）<input
              v-model="batchPattern"
              class="field mt-1 font-mono"
              maxlength="200"
              placeholder="如 (.+?)[-_－].*$ —— 取分隔符前的部分"
          /></label>
          <p v-if="batchPattern.trim() && !batchRegex" class="text-xs text-red-600 dark:text-red-400">
            不是合法的正则表达式
          </p>
          <p class="text-xs font-normal text-slate-500 dark:text-slate-400">
            标识依次唯一匹配 external_id → 姓名 → 邮箱 @ 前缀（忽略大小写）；匹配到多个或零个获奖人的文件会被跳过。
          </p>
          <label class="btn-primary w-fit cursor-pointer"
            >选择 PDF 文件<input
              class="hidden"
              type="file"
              accept="application/pdf,.pdf"
              multiple
              @change="
                onBatchFilesChange(($event.target as HTMLInputElement).files);
                ($event.target as HTMLInputElement).value = ''
              "
          /></label>
        </div>
        <div v-if="batchPreview.length" class="mt-4 max-h-56 overflow-auto">
          <table class="w-full text-left text-sm">
            <thead class="text-slate-600 dark:text-slate-300">
              <tr>
                <th class="p-2">文件名</th>
                <th class="p-2">提取标识</th>
                <th class="p-2">匹配获奖人</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in batchPreview"
                :key="row.file.name"
                class="border-t border-slate-200 dark:border-slate-700"
              >
                <td class="p-2">{{ row.file.name }}</td>
                <td class="p-2 font-mono text-xs">{{ row.key ?? '—' }}</td>
                <td class="p-2">
                  <span v-if="row.winner" class="text-emerald-600 dark:text-emerald-400"
                    >{{ row.winner.name }}（{{ row.winner.email }}）</span
                  >
                  <span v-else class="text-red-600 dark:text-red-400">未唯一匹配，将跳过</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <button
          class="btn-primary mt-4"
          :disabled="busy || batchPreview.length === 0 || !batchRegex"
          @click="submitBatchUpload"
        >
          上传 {{ batchPreview.length }} 个文件
        </button>
        <p class="mt-2 text-xs text-slate-500 dark:text-slate-400">
          预览基于当前获奖人列表，提交时以服务器最新数据重新匹配为准。
        </p>
        <div v-if="batchResult" class="mt-4">
          <p class="text-sm font-semibold">
            上传成功 {{ batchResult.uploaded.length }} / {{ batchResult.total }}
          </p>
          <ul
            v-if="batchResult.skipped.length"
            class="mt-2 space-y-1 text-sm text-red-700 dark:text-red-300"
          >
            <li v-for="item in batchResult.skipped" :key="item.filename">
              {{ item.filename }}：{{ item.reason }}
            </li>
          </ul>
        </div>
      </div>
    </div>

    <div
      v-if="certificatesWinner"
      class="fixed inset-0 z-30 grid place-items-center bg-slate-950/40 p-4"
      @click.self="certificatesWinner = null"
    >
      <div class="card max-h-[85vh] w-full max-w-xl overflow-auto">
        <div class="flex items-start justify-between">
          <div>
            <h2 class="text-xl font-bold">获奖证书</h2>
            <p class="mt-1 text-sm text-slate-500 dark:text-slate-400">
              {{ certificatesWinner.name }} · {{ certificatesWinner.email }}（可上传多份 PDF）
            </p>
          </div>
          <button type="button" @click="certificatesWinner = null">关闭</button>
        </div>
        <div class="mt-4 grid gap-3 rounded-lg bg-slate-50 p-4 dark:bg-slate-800">
          <label class="text-sm font-medium"
            >证书标题（选填，留空使用文件名）<input
              v-model="certificateUploadTitle"
              class="field mt-1"
              maxlength="200"
              placeholder="如 一等奖证书"
          /></label>
          <label class="btn-primary w-fit cursor-pointer"
            >上传证书 PDF<input
              class="hidden"
              type="file"
              accept="application/pdf,.pdf"
              multiple
              @change="
                uploadCertificates(($event.target as HTMLInputElement).files);
                ($event.target as HTMLInputElement).value = ''
              "
          /></label>
          <p class="text-xs font-normal text-slate-500 dark:text-slate-400">
            仅接受 PDF 文件，每份最大 10 MB；上传后获奖人可在证书下载页用兑换码获取。
          </p>
        </div>
        <p v-if="certificatesLoading" class="mt-4 text-sm text-slate-500 dark:text-slate-400">
          正在加载证书…
        </p>
        <div v-else-if="certificates.length === 0" class="mt-4 text-sm text-slate-500 dark:text-slate-400">
          尚未上传证书
        </div>
        <ul v-else class="mt-4 space-y-2">
          <li
            v-for="certificate in certificates"
            :key="certificate.id"
            class="flex items-center justify-between gap-3 rounded-lg border border-slate-200 p-3 dark:border-slate-700"
          >
            <div class="min-w-0">
              <p class="truncate font-medium">{{ certificate.title }}</p>
              <p class="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                {{ certificate.filename }} · {{ formatSize(certificate.byte_size) }}
              </p>
            </div>
            <div class="flex shrink-0 gap-3 text-sm">
              <button
                class="text-blue-600 dark:text-blue-400 disabled:text-slate-300"
                :disabled="busy"
                @click="downloadCertificate(certificate)"
              >
                下载
              </button>
              <button
                class="text-blue-600 dark:text-blue-400 disabled:text-slate-300"
                :disabled="busy"
                @click="renameCertificate(certificate)"
              >
                改标题
              </button>
              <button
                class="text-red-600 dark:text-red-400 disabled:text-slate-300"
                :disabled="busy"
                @click="deleteCertificate(certificate)"
              >
                删除
              </button>
            </div>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>
