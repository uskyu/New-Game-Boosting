<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { formatPrice, parseDate } from '@/utils/display'

const clock = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23',
})
function formatDateTime(raw) {
  const date = parseDate(raw)
  return date ? clock.format(date) : '—'
}

const props = defineProps({ order: { type: Object, required: true } })
const emit = defineEmits(['close'])
const dialog = ref(null)
const attempts = computed(() => [...props.order.attempts].reverse())
const queryLabels = {
  PAID: '已付款', UNPAID: '未支付', NOT_FOUND: '上游未找到订单',
  AMOUNT_MISMATCH: '金额不一致', ERROR: '未能确认', UNSUPPORTED: '通道不支持查单',
}
const qrLabels = { ISSUING: '取码中', READY: '已取码', FAILED: '取码失败', PAID: '已付款' }
const errors = {
  'PAY-012': '上游付款流水被其他尝试使用',
  'PAY-009': '取码请求未成功', 'PAY-010': '未返回对应渠道的官方付款码', 'PAY-011': '支付单信息不符',
  'PAY-002': '支付参数异常', 'PAY-003': '未观察到跳转', 'PAY-004': '表单提交异常',
  'PAY-005': '无法确认支付状态', 'PAY-007': '通道不可用',
}
const mismatchLabels = {
  pid: '商户号', type: '支付渠道', out_trade_no: '商户订单号', trade_no: '上游流水号', money: '金额', qrcode: '付款码',
}
function mismatchLabel(reason) {
  const field = mismatchLabels[reason.replace(/^conflict_/, '')] || '订单信息'
  return reason.startsWith('conflict_') ? `内外层${field}冲突` : `${field}不一致或无效`
}
let focus, overflow
onMounted(() => {
  focus = document.activeElement
  overflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  dialog.value?.focus()
})
onBeforeUnmount(() => {
  document.body.style.overflow = overflow
  focus?.focus()
})
</script>

<template>
  <Teleport to="body">
    <div class="modal-scrim modal-scrim--sheet" @click.self="emit('close')" @keydown.esc.prevent="emit('close')">
      <section ref="dialog" role="dialog" aria-modal="true" tabindex="-1" aria-labelledby="checkout-log-title"
        class="modal-card modal-sheet !max-w-lg overflow-y-auto">
        <header class="flex items-center justify-between gap-2">
          <h3 id="checkout-log-title" class="text-xl font-semibold text-ink-1">支付诊断 · {{ attempts.length }} 次</h3>
          <button type="button" class="btn-ghost min-h-[44px]" @click="emit('close')">关闭</button>
        </header>
        <p class="break-all text-sm text-ink-2">{{ formatPrice(order.payable_amount ?? order.amount) }}<template v-if="order.payable_amount != null && Number(order.payable_amount) !== Number(order.amount)">（面额 {{ formatPrice(order.amount) }}）</template> · 本站单号 {{ order.trade_no }}</p>
        <p class="mt-1 text-xs text-ink-2">支付入口截止 {{ formatDateTime(order.expires_at) }} · 页面离开不代表付款成功</p>
        <article v-for="entry in attempts" :key="entry.sequence" class="mt-3 space-y-1.5 rounded-tile border border-line-1 p-3 text-xs leading-5 text-ink-2">
          <div class="flex flex-wrap justify-between gap-1 font-medium text-ink-1">
            <span>第 {{ entry.sequence }} 次 · {{ entry.device }}</span>
            <time>{{ formatDateTime(entry.attempted_at) }}</time>
          </div>
          <p v-if="entry.needs_review" class="message-warning" role="alert">此笔付款存在流水冲突或额外扣款。请按下方单号核对资金和退款，勿重复入账。</p>
          <p class="select-all break-all font-mono">送单号 {{ entry.trade_no }}</p>
          <p v-if="entry.provider_no" class="select-all break-all font-mono">平台流水 {{ entry.provider_no }}</p>
          <p v-if="entry.qr_state">{{ order.payment_method === 'wxpay' ? '微信' : '支付宝' }}站内二维码 · {{ qrLabels[entry.qr_state] || '未知状态' }} · {{ formatDateTime(entry.submitted_at) }}</p>
          <p v-else>提交表单：{{ entry.submitted_at ? formatDateTime(entry.submitted_at) : '未收到信号' }}</p>
          <p v-if="!entry.qr_state">页面离开：{{ entry.left_at ? formatDateTime(entry.left_at) : '未收到信号' }}</p>
          <p v-if="entry.returned_at">返回钱包：{{ formatDateTime(entry.returned_at) }}</p>
          <p v-if="entry.paid_at" class="font-medium text-success">已确认付款 · {{ formatDateTime(entry.paid_at) }}</p>
          <p v-if="entry.checked_at">上次查单：{{ queryLabels[entry.query_result] || '未知' }} · {{ formatDateTime(entry.checked_at) }}</p>
          <div v-if="entry.qr_mismatch" class="rounded-lg bg-surface-3 px-3 py-2 text-ink-1">
            <p class="font-medium">{{ mismatchLabel(entry.qr_mismatch) }}</p>
            <p v-if="entry.qr_quoted_amount != null" class="tabular-nums">
              实际应付 {{ formatPrice(entry.qr_quoted_amount) }}<template v-if="Number(entry.qr_quoted_amount) !== Number(order.amount)">（面额 {{ formatPrice(order.amount) }}）</template>
            </p>
          </div>
          <p v-if="entry.last_error" class="text-warning">{{ entry.last_error }} {{ errors[entry.last_error] }} · {{ formatDateTime(entry.error_at) }}</p>
        </article>
      </section>
    </div>
  </Teleport>
</template>
