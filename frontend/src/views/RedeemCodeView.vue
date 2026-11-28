<script setup lang="ts">
import { push } from 'notivue'
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { api, ApiError } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useRedemptionStore } from '@/stores/redemption'

const code = ref('')
const busy = ref(false)
const auth = useAuthStore()
const redemption = useRedemptionStore()
const router = useRouter()
const route = useRoute()

const codeErrorMessages: Record<string, string> = {
  invalid_redemption_code: '兑换码不存在，请检查后重试',
  redemption_code_redeemed: '该兑换码已使用',
  redemption_code_disabled: '该兑换码已被撤销，请联系管理员',
  quota_exhausted: '该兑换码没有兑换额度，仅可用于下载证书（见下方证书下载入口）',
  event_not_active: '比赛尚未开放兑换，请稍后再试',
  event_closed: '比赛兑换已关闭',
  redemption_expired: '该比赛已超过兑换截止时间',
}

async function verify() {
  busy.value = true
  auth.redemptionCode = code.value.trim().toUpperCase()
  redemption.resetSelection()
  try {
    await api('/api/public/code/verify', { method: 'POST' })
    await router.push('/redeem/prizes')
  } catch (caught) {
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

onMounted(async () => {
  const queryCode = Array.isArray(route.query.code) ? route.query.code[0] : route.query.code
  if (!queryCode) return
  code.value = queryCode.trim().toUpperCase()
  await router.replace({ path: '/redeem' })
  await verify()
})
</script>

<template>
  <main
    class="grid min-h-screen place-items-center bg-gradient-to-br from-blue-50 via-white to-indigo-50 p-6 dark:from-slate-900 dark:via-slate-950 dark:to-slate-900"
  >
    <form class="card w-full max-w-md" @submit.prevent="verify">
      <p class="text-sm font-semibold uppercase tracking-[0.18em] text-blue-600 dark:text-blue-400">PrizePass</p>
      <h1 class="mt-2 text-3xl font-bold">兑换你的奖品</h1>
      <p class="mt-2 text-sm text-slate-500 dark:text-slate-400">请输入邮件中收到的 12 位兑换码。</p>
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
        {{ busy ? '验证中…' : '验证兑换码' }}
      </button>
      <router-link
        class="mt-4 block text-center text-sm text-blue-600 hover:underline dark:text-blue-400"
        to="/certificates"
      >
        只想下载获奖证书？前往证书下载
      </router-link>
    </form>
  </main>
</template>
