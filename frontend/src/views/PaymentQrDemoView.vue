<script setup>
import { ref } from 'vue'

import PaymentQrDemo from '@/components/PaymentQrDemo.vue'
import { PAYMENT_DEMO_FIXTURES as demo } from '@/data/paymentDemoFixtures'

const resetToken = ref(0)
const completed = ref(false)
const currentStatus = ref({ ...demo.defaultState })

function resetDemo() {
  resetToken.value += 1
  completed.value = false
  currentStatus.value = { ...demo.defaultState }
}
</script>

<template>
  <div class="page-shell min-w-0 space-y-6">
    <header class="space-y-2">
      <p class="eyebrow">DEV ONLY / PAYMENT QR</p>
      <h1 class="section-title">支付二维码 Demo</h1>
      <p class="section-copy">仅本地演示：不会创建充值单、不会扣款、不会改变余额。</p>
    </header>

    <section class="surface-card space-y-4 p-4 md:p-5" aria-labelledby="payment-demo-summary">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 id="payment-demo-summary" class="text-[17px] font-semibold">当前状态摘要</h2>
        <div class="flex flex-wrap gap-2">
          <button type="button" class="btn-secondary min-h-[44px]" @click="resetDemo">重置 Demo</button>
          <button type="button" class="btn-primary min-h-[44px]" :disabled="completed" @click="completed = true">模拟完成</button>
        </div>
      </div>
      <div role="status" aria-live="polite" class="flex flex-wrap gap-2">
        <span v-for="(value, key) in currentStatus" :key="key" class="tag">{{ demo[key].label }} · {{ value }}</span>
        <strong v-if="completed" class="text-sm text-ink-1">演示已完成，余额没有改变。</strong>
      </div>
    </section>

    <PaymentQrDemo :key="resetToken" @status-change="currentStatus = $event" />
  </div>
</template>
