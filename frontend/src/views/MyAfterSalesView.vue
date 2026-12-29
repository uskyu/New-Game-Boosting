<script setup>
import { computed, ref, watch } from 'vue'
import AfterSaleStatusModal from '@/components/AfterSaleStatusModal.vue'
import { getAfterSaleStatusLabel, getAfterSaleStatusTagClass } from '@/stores/afterSales'
import { useAuthStore } from '@/stores/auth'
import { useNotificationsStore } from '@/stores/notifications'
import api from '@/utils/api'
import { formatDateTime, formatPrice } from '@/utils/display'

const auth = useAuthStore()
const notifications = useNotificationsStore()
const role = ref('booster')
const status = ref('PENDING')
const roles = { booster: '我收到的', requester: '我发起的' }
const states = { PENDING: '待处理', PROCESSED: '已处理' }
const page = ref(1)
const pageSize = 20
const items = ref([])
const loading = ref(false)
const error = ref('')
const selected = ref(null)
const showSale = ref(false)
const received = computed(() => role.value === 'booster')
let sequence = 0

async function load(p = 1) {
  const current = ++sequence
  loading.value = true
  error.value = ''
  try {
    // 不覆盖钱包用于判断待处理售后的 store 列表。
    const { data } = await api.get('/after-sales/mine', {
      params: { role: role.value, status: status.value, page: p, page_size: pageSize },
    })
    if (current !== sequence) return
    if (!data.length && p > 1) {
      if (p > page.value) {
        error.value = '已是最后一页'
        return
      }
      return load(p - 1)
    }
    items.value = data
    page.value = p
  } catch (err) {
    if (current === sequence) error.value = err.message || '售后记录加载失败'
  } finally {
    if (current === sequence) loading.value = false
  }
}

function open(item) {
  selected.value = item
  showSale.value = true
}

watch([role, status, () => auth.user?.id], () => {
  items.value = []
  page.value = 1
  showSale.value = false
  load()
}, { immediate: true })
watch(() => notifications.importantCount, (next, prev) => {
  if (next > prev && received.value && status.value === 'PENDING' && page.value === 1) load()
})
</script>

<template>
  <div class="page-shell max-w-4xl space-y-3">
    <section class="surface-card space-y-3 p-4 sm:p-5">
      <div class="flex items-center justify-between">
        <h1 class="text-xl font-semibold text-ink-1">我的售后</h1>
        <router-link to="/profile" class="inline-flex min-h-11 items-center text-sm text-primary">返回我的</router-link>
      </div>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="tab-bar" role="group" aria-label="售后方向">
          <button v-for="(label, key) in roles" :key="key" :class="role === key ? 'tab-pill-active' : 'tab-pill'" :aria-pressed="role === key" @click="role = key">{{ label }}</button>
        </div>
        <div class="flex gap-1" role="group" aria-label="处理状态">
          <button v-for="(label, key) in states" :key="key" class="min-h-11" :class="status === key ? 'filter-pill-active' : 'filter-pill'" :aria-pressed="status === key" @click="status = key">{{ label }}</button>
        </div>
      </div>
    </section>
    <p v-if="error" class="message-error" role="alert">{{ error }} <button @click="load(page)">刷新</button></p>
    <p v-if="loading" class="surface-card p-6 text-center text-ink-2" aria-live="polite">正在加载售后记录…</p>
    <p v-else-if="!items.length && !error" class="surface-card p-8 text-center text-ink-2">暂无{{ states[status] }}的售后申请</p>
    <article v-for="item in items" v-else :key="item.id" class="surface-card p-4">
      <button class="w-full text-left" @click="open(item)">
        <div class="flex items-start justify-between gap-3">
          <h2 class="min-w-0 break-words font-semibold text-ink-1">{{ item.order?.title || item.order?.game_name || `订单 #${item.order_id}` }}</h2>
          <span class="tag shrink-0" :class="getAfterSaleStatusTagClass(item.status)">{{ getAfterSaleStatusLabel(item.status) }}</span>
        </div>
        <p class="mt-1 line-clamp-2 break-words text-sm text-ink-2">{{ item.reason }}</p>
        <p class="mt-2 flex flex-wrap items-center gap-x-3 text-xs text-ink-2">
          <strong class="text-base text-price">{{ formatPrice(item.amount) }}</strong>
          <span>{{ received ? item.requester?.username : item.booster?.username }}</span>
          <span>{{ formatDateTime(item.created_at) }}</span>
        </p>
      </button>
      <div class="mt-1 flex items-center justify-between text-sm text-primary">
        <router-link class="inline-flex min-h-11 items-center" :to="`/orders/${item.order_id}`">订单 #{{ item.order_id }}</router-link>
        <button class="min-h-11" @click="open(item)">查看售后详情 →</button>
      </div>
    </article>
    <nav v-if="page > 1 || items.length === pageSize" class="flex items-center justify-center gap-4">
      <button class="btn-secondary" :disabled="loading || page <= 1" @click="load(page - 1)">上一页</button>
      <span>第 {{ page }} 页</span>
      <button class="btn-secondary" :disabled="loading || items.length < pageSize" @click="load(page + 1)">下一页</button>
    </nav>
    <AfterSaleStatusModal v-model="showSale" :order-id="selected?.order_id" :after-sale-id="selected?.id"
      :viewer-role="received ? 'booster' : 'boss'" @withdrawn="load(page)" @accepted="load(page)" />
  </div>
</template>
