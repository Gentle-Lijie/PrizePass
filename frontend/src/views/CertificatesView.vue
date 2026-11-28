<script setup lang="ts">
import { push } from 'notivue'
import { ref } from 'vue'
import { useRoute } from 'vue-router'

import { api, ApiError, downloadPublic } from '@/api/client'
import type { PublicCertificateList, WinnerCertificateRecord } from '@/api/types'
import { useAuthStore } from '@/stores/auth'

const code = ref('')
const busy = ref(false)
const list = ref<PublicCertificateList | null>(null)
const auth = useAuthStore()
const route = useRoute()

const codeErrorMessages: Record<string, string> = {
  invalid_redemption_code: '兑换码不存在，请检查后重试',
  redemption_code_disabled: '该兑换码已被撤销，请联系管理员',
}

async function lookup() {
  busy.value = true
  auth.redemptionCode = code.value.trim().toUpperCase()
  try {
    list.value = await api<PublicCertificateList>('/api/public/certificates')
  } catch (caught) {
    list.value = null
    auth.clearRedemptionCode()
    push.error(
      caught instanceof ApiError
        ? (codeErrorMessages[caught.code] ?? caught.message)
        : '暂时无法连接服务器，请稍后重试',
    )
  } finally {
    busy.value = false
  }
}

function reset() {
  list.value = null
  auth.clearRedemptionCode()
}

function downloadCertificate(certificate: WinnerCertificateRecord) {
  void downloadPublic(`/api/public/certificates/${certificate.id}/download`, certificate.filename)
}

function formatSize(bytes: number) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

// /certificates?code=... jumps straight into the list, mirroring /redeem.
if (route.query.code) {
  const queryCode = Array.isArray(route.query.code) ? route.query.code[0] : route.query.code
  if (queryCode) {
    code.value = queryCode.trim().toUpperCase()
    void lookup()
  }
}
</script>

<template>
  <main
    class="grid min-h-screen place-items-center bg-gradient-to-br from-blue-50 via-white to-indigo-50 p-6 dark:from-slate-900 dark:via-slate-950 dark:to-slate-900"
  >
    <form v-if="!list" class="card w-full max-w-md" @submit.prevent="lookup">
      <p class="text-sm font-semibold uppercase tracking-[0.18em] text-blue-600 dark:text-blue-400">PrizePass</p>
      <h1 class="mt-2 text-3xl font-bold">下载获奖证书</h1>
      <p class="mt-2 text-sm text-slate-500 dark:text-slate-400">
        请输入邮件中收到的 12 位兑换码；兑换过或已过期的码同样可以下载证书。
      </p>
      <label class="mt-6 block text-sm font-medium" for="code">兑换码</label>
      <input
        id="code"
        v-model="code"
        class="field mt-2 text-center font-mono text-xl uppercase tracking-[0.2em]"
        maxlength="12"
        minlength="12"
        autocomplete="off"
        required
      />
      <button class="btn-primary mt-4 w-full" :disabled="busy || code.trim().length !== 12">
        {{ busy ? '查询中…' : '查看我的证书' }}
      </button>
    </form>
    <section v-else class="card w-full max-w-lg">
      <div class="flex items-start justify-between gap-3">
        <div class="min-w-0">
          <p class="text-sm font-semibold uppercase tracking-[0.18em] text-blue-600 dark:text-blue-400">PrizePass</p>
          <h1 class="mt-2 text-2xl font-bold">{{ list.winner.name }} 的证书</h1>
          <p class="mt-1 text-sm text-slate-500 dark:text-slate-400">
            {{ list.winner.email
            }}<template v-if="list.winner.award_name"> · {{ list.winner.award_name }}</template>
          </p>
        </div>
        <button class="btn-secondary shrink-0" @click="reset">换个兑换码</button>
      </div>
      <div
        v-if="list.redeem_available"
        class="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-blue-200 bg-blue-50 p-4 text-sm dark:border-blue-900/60 dark:bg-blue-950/40"
      >
        <p>你的兑换码还未使用，可以在额度内挑选奖品</p>
        <router-link
          class="shrink-0 font-semibold text-blue-600 hover:underline dark:text-blue-400"
          :to="{ path: '/redeem', query: { code: auth.redemptionCode } }"
        >
          前往兑换奖品 →
        </router-link>
      </div>
      <ul v-if="list.certificates.length" class="mt-5 space-y-2">
        <li
          v-for="certificate in list.certificates"
          :key="certificate.id"
          class="flex items-center justify-between gap-3 rounded-xl border border-slate-200 p-4 dark:border-slate-700"
        >
          <div class="min-w-0">
            <p class="truncate font-semibold">{{ certificate.title }}</p>
            <p class="mt-1 text-xs text-slate-500 dark:text-slate-400">
              {{ certificate.filename }} · {{ formatSize(certificate.byte_size) }}
            </p>
          </div>
          <button
            class="btn-primary shrink-0 px-4 py-2 text-sm"
            @click="downloadCertificate(certificate)"
          >
            下载 PDF
          </button>
        </li>
      </ul>
      <p v-else class="mt-5 text-sm text-slate-500 dark:text-slate-400">
        管理员尚未上传你的证书，请稍后再来查看。
      </p>
    </section>
  </main>
</template>
