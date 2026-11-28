<script setup lang="ts">
import { ArrowRight } from 'lucide-vue-next'
import { useRouter } from 'vue-router'

const router = useRouter()

function goRedeem() {
  router.push('/redeem')
}
function goCertificates() {
  router.push('/certificates')
}
function goAdmin() {
  router.push('/admin')
}
</script>

<template>
  <div
    class="flex min-h-dvh flex-col bg-gradient-to-br from-blue-50 via-white to-indigo-50 text-ink dark:from-slate-900 dark:via-slate-950 dark:to-slate-900"
  >
    <header class="mx-auto flex w-full max-w-6xl items-center justify-between px-4 py-5 sm:px-6">
      <a href="/" class="flex items-center gap-2.5">
        <span class="grid h-8 w-8 place-items-center rounded-lg bg-accent font-bold text-white">P</span>
        <span class="text-sm font-semibold uppercase tracking-[0.18em] text-blue-600 dark:text-blue-400"
          >PrizePass</span
        >
      </a>
      <nav>
        <button
          class="rounded-lg px-3 py-2 text-sm font-medium text-slate-600 transition hover:text-ink dark:text-slate-300 dark:hover:text-white"
          @click="goAdmin"
        >
          管理后台
        </button>
      </nav>
    </header>

    <main class="grid flex-1 place-content-center px-6 py-16 text-center sm:py-24">
      <h1 class="hero-title font-bold tracking-tight">PrizePass</h1>
      <div class="mt-10 flex flex-wrap items-center justify-center gap-4 sm:mt-12">
        <button class="btn-primary inline-flex items-center gap-2" @click="goRedeem">
          兑换奖品
          <ArrowRight class="h-4 w-4" />
        </button>
        <button class="btn-secondary" @click="goCertificates">下载证书</button>
      </div>
    </main>

    <footer
      class="mx-auto flex w-full max-w-6xl flex-col items-center gap-2 px-4 py-4 text-xs text-slate-500 sm:flex-row sm:justify-center sm:gap-5 sm:px-6 dark:text-slate-400"
    >
      <a
        href="https://beian.miit.gov.cn/"
        target="_blank"
        rel="noopener noreferrer"
        class="hover:text-ink dark:hover:text-slate-200"
        >沪ICP备2025155706号-1</a
      >
      <a
        href="http://www.beian.gov.cn/portal/registerSystemInfo/"
        target="_blank"
        rel="noopener noreferrer"
        class="hover:text-ink dark:hover:text-slate-200"
        >沪公网安备 31011002007744号</a
      >
    </footer>
  </div>
</template>

<style scoped>
/* Fluid hero title: viewport-driven between rem bounds, max ≈ 2.3× min so
   browser zoom and OS text scaling can still resize it (WCAG 1.4.4). */
.hero-title {
  font-size: clamp(3rem, 1.2rem + 8.5vw, 7rem);
  line-height: 1.08;
}
</style>
