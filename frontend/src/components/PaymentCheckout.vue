<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { formatPrice } from '@/utils/display'
import { rechargeWindow } from '@/utils/rechargePayment'

const props = defineProps({
  checkout: { type: Object, required: true },
  now: { type: Number, required: true },
  copyResult: { type: Object, default: null },
})
const emit = defineEmits(['close', 'check', 'copy'])
const channel = computed(() => props.checkout.payment_method === 'wxpay' ? '微信' : '支付宝')
const timing = computed(() => rechargeWindow(props.checkout, props.now))
const dialog = ref(null)
const closeButton = ref(null)
const checkButton = ref(null)
const brokenImage = ref(false)
let previousFocus, previousOverflow
onMounted(() => {
  previousFocus = document.activeElement
  previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  dialog.value?.focus({ preventScroll: true })
})
onBeforeUnmount(() => {
  document.body.style.overflow = previousOverflow
  previousFocus?.focus?.({ preventScroll: true })
})

function keepFocus(event) {
  const first = closeButton.value
  const last = checkButton.value?.disabled ? dialog.value.querySelector('[data-copy]') : checkButton.value
  if (event.shiftKey && [first, dialog.value].includes(document.activeElement)) {
    event.preventDefault()
    last?.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first?.focus()
  }
}
</script>

<template>
  <Teleport to="body">
    <div class="modal-scrim" @click.self="emit('close')" @keydown.esc.stop.prevent="emit('close')" @keydown.tab="keepFocus">
      <section ref="dialog" role="dialog" aria-modal="true" aria-labelledby="qr-title" tabindex="-1"
        class="modal-card !max-w-[396px] overflow-y-auto !p-5 outline-none">
        <header class="flex items-center justify-between gap-3">
          <h3 id="qr-title" class="flex items-center gap-2 text-lg font-semibold text-ink-1">
            <svg aria-hidden="true" viewBox="0 0 24 24" class="h-6 w-6 text-primary" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M3 8V4a1 1 0 0 1 1-1h4m8 0h4a1 1 0 0 1 1 1v4m0 8v4a1 1 0 0 1-1 1h-4m-8 0H4a1 1 0 0 1-1-1v-4M3 12h18" />
            </svg>
            {{ channel }}扫码支付
          </h3>
          <button ref="closeButton" type="button" class="btn-ghost -mr-2 min-h-11 min-w-11 !px-2 text-xl" aria-label="关闭收银台" @click="emit('close')">×</button>
        </header>
        <div class="text-center">
          <div class="text-[34px] font-semibold leading-tight tabular-nums text-ink-1">{{ formatPrice(checkout.payable_amount ?? checkout.amount) }}</div>
          <p v-if="checkout.payable_amount != null && Number(checkout.payable_amount) !== Number(checkout.amount)" class="mt-0.5 text-xs text-ink-2">充值面额 {{ formatPrice(checkout.amount) }}，支付平台浮动后实付</p>
          <p v-if="!timing.expired" class="mt-1 text-sm text-ink-2">支付入口剩余 <strong class="tabular-nums text-primary">{{ timing.countdown }}</strong></p>
          <p v-if="timing.expired" class="message-warning my-4">本次支付入口已过期，请勿再扫码。已付款仍可核对到账。</p>
          <p v-else-if="brokenImage" class="message-warning my-4">二维码加载失败，请关闭后从充值记录重新打开。</p>
          <p v-else-if="checkout.warning" class="message-warning my-4">暂时隐藏付款码，等待支付平台确认订单状态。</p>
          <img v-else-if="!checkout.suspended" :src="checkout.image" :alt="`本笔充值的${channel}付款二维码`" draggable="false"
            class="mx-auto my-3 aspect-square w-full max-w-[240px] rounded-xl border border-line-1 bg-white" @error="brokenImage = true" />
          <p v-if="!timing.expired && !brokenImage && !checkout.warning && !checkout.suspended" class="text-sm font-medium text-ink-1">使用{{ channel }}扫一扫，核对金额和收款方</p>
          <p v-if="!timing.expired && !brokenImage && !checkout.warning && !checkout.suspended" class="mt-1 text-xs text-ink-2">同一手机可尝试截图，在{{ channel }}扫一扫中选择相册识别。</p>
          <p role="status" class="mt-3 text-sm" :class="checkout.warning ? 'text-warning' : 'text-primary'">
            {{ checkout.checking ? '正在核对支付结果…' : timing.expired ? '请核对是否到账' : checkout.note || '等待支付 · 到账后自动关闭' }}
          </p>
        </div>
        <div class="mt-3 flex min-w-0 items-center gap-2 border-t border-line-1 pt-1 text-xs text-ink-2">
          <span class="shrink-0">单号</span>
          <span class="min-w-0 flex-1 select-all break-all font-mono">{{ checkout.trade_no }}</span>
          <button data-copy type="button" class="btn-ghost min-h-11 min-w-11 shrink-0 !px-1" @click="emit('copy', checkout.trade_no)">{{ copyResult?.tradeNo === checkout.trade_no ? (copyResult.copied ? '已复制' : '请长按') : '复制' }}</button>
        </div>
        <button ref="checkButton" type="button" class="btn-primary min-h-11 w-full" :disabled="checkout.checking" @click="emit('check')">
          {{ checkout.checking ? '核对中…' : '我已付款，检查到账' }}
        </button>
        <p class="mt-2 text-center text-xs leading-5 text-ink-3">已扣款请勿重复支付。关闭后可从充值记录查看原单。</p>
      </section>
    </div>
  </Teleport>
</template>
