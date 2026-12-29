<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import { PAYMENT_DEMO_FIXTURES as demo } from '@/data/paymentDemoFixtures'

const emit = defineEmits(['status-change'])
const activeSection = ref('qr')
const state = reactive({ ...demo.defaultState })
watch(state, () => emit('status-change', { ...state }))

let qrTimer
function reloadQr() {
  clearTimeout(qrTimer)
  state.qr = 'loading'
  qrTimer = setTimeout(() => { state.qr = 'ready' }, demo.qr.delayMs)
}

onMounted(reloadQr)
onBeforeUnmount(() => clearTimeout(qrTimer))

const payUrl = computed(() => state.link === 'invalid' ? demo.link.incompleteUrl : demo.link.payUrl)
const fields = computed(() => new URL(payUrl.value).searchParams)
const complete = computed(() => demo.link.requiredFields.every((key) => fields.value.get(key)?.trim()))
const canOpen = computed(() => complete.value && state.link === 'valid')
const copying = ref(false)
const copyNotice = ref('')

function simulateOpen() {
  if (canOpen.value) state.link = 'opened'
}

async function copyPayUrl() {
  if (copying.value) return
  copying.value = true
  copyNotice.value = ''
  try {
    await navigator.clipboard.writeText(payUrl.value)
    copyNotice.value = '已复制演示链接。'
  } catch {
    copyNotice.value = '复制失败，请手动选择上方链接复制。'
  } finally {
    copying.value = false
  }
}

// 只有模拟拒绝和过期能进入重签，成功或重试耗尽后必须重置整个演示。
const canResign = computed(() => ['forbidden', 'expired'].includes(state.hotlink))
function resignOnce() {
  if (canResign.value) state.hotlink = 'resignOnce'
}
</script>

<template>
  <section class="min-w-0 space-y-3" aria-label="支付演示场景">
    <p class="text-[13px] text-ink-2">仅本地演示：不会创建充值单、不会扣款、不会改变余额。</p>
    <div class="grid grid-cols-3 gap-1 lg:hidden" role="group" aria-label="切换演示场景">
      <button
        v-for="(_, key) in demo.defaultState"
        :key="key"
        type="button"
        :class="activeSection === key ? 'tab-pill-active' : 'tab-pill'"
        :aria-pressed="activeSection === key"
        :aria-controls="`payment-demo-${key}`"
        @click="activeSection = key"
      >{{ demo[key].label }}</button>
    </div>

    <div class="grid min-w-0 grid-cols-1 gap-4 lg:grid-cols-3">
      <article
        id="payment-demo-qr"
        class="surface-card min-w-0 space-y-4 p-4 md:p-5"
        :class="{ 'hidden lg:block': activeSection !== 'qr' }"
        aria-labelledby="qr-heading"
      >
        <header class="flex flex-wrap items-center justify-between gap-2">
          <h2 id="qr-heading" class="text-[17px] font-semibold">二维码演示</h2>
          <span class="tag">{{ state.qr }}</span>
        </header>
        <div class="qr-preview" :aria-busy="state.qr === 'loading'">
          <img
            v-if="state.qr === 'ready'"
            :src="demo.qr.image"
            alt="本地可解码演示二维码，不可用于真实支付"
            width="188"
            height="188"
            @error="state.qr = 'error'"
          />
          <span v-else class="text-sm text-ink-2">{{ state.qr === 'loading' ? '加载中…' : '二维码不可用' }}</span>
        </div>
        <p role="status" aria-live="polite" aria-label="二维码状态">{{ demo.qr.states[state.qr] }}</p>
        <div class="actions">
          <button type="button" class="btn-secondary" :disabled="state.qr === 'loading'" @click="reloadQr">重新加载二维码</button>
          <button type="button" class="btn-ghost" :disabled="state.qr === 'loading'" @click="state.qr = 'error'">模拟加载失败</button>
          <button type="button" class="btn-ghost" :disabled="state.qr === 'loading'" @click="state.qr = 'expired'">模拟二维码过期</button>
        </div>
      </article>

      <article
        id="payment-demo-link"
        class="surface-card min-w-0 space-y-4 p-4 md:p-5"
        :class="{ 'hidden lg:block': activeSection !== 'link' }"
        aria-labelledby="link-heading"
      >
        <header class="flex flex-wrap items-center justify-between gap-2">
          <h2 id="link-heading" class="text-[17px] font-semibold">支付链接演示</h2>
          <span class="tag">{{ state.link }}</span>
        </header>
        <dl>
          <dt>演示金额</dt>
          <dd class="stat-value text-price">¥{{ demo.link.amount }}</dd>
          <dt>本站单号（模拟）</dt>
          <dd>{{ demo.link.orderNo }}</dd>
          <dt>假 pay_url</dt>
          <dd class="select-all"><code>{{ payUrl }}</code></dd>
          <dt>字段名摘要</dt>
          <dd>{{ Array.from(fields.keys()).join(' · ') }}</dd>
        </dl>
        <p role="status" aria-live="polite" aria-label="支付链接状态">
          {{ complete ? demo.link.states[state.link] : demo.link.states.invalid }}
        </p>
        <div class="actions">
          <button type="button" class="btn-secondary" :disabled="copying" @click="copyPayUrl">复制假 pay_url</button>
          <button type="button" class="btn-secondary" :disabled="!canOpen" @click="simulateOpen">模拟打开</button>
        </div>
        <p v-if="copyNotice" role="status" aria-live="polite">{{ copyNotice }}</p>
        <div class="actions" role="group" aria-label="切换链接示例">
          <button
            v-for="(label, key) in { valid: '模拟有效', expired: '模拟过期', invalid: '模拟参数无效' }"
            :key="key"
            type="button"
            class="btn-ghost"
            :disabled="copying"
            :aria-pressed="state.link === key"
            @click="state.link = key; copyNotice = ''"
          >{{ label }}</button>
        </div>
      </article>

      <article
        id="payment-demo-hotlink"
        class="surface-card min-w-0 space-y-4 p-4 md:p-5"
        :class="{ 'hidden lg:block': activeSection !== 'hotlink' }"
        aria-labelledby="hotlink-heading"
      >
        <header class="flex flex-wrap items-center justify-between gap-2">
          <h2 id="hotlink-heading" class="text-[17px] font-semibold">防盗链演示</h2>
          <span class="tag">{{ state.hotlink }}</span>
        </header>
        <p class="text-sm text-ink-2">
          Referer/Origin 不是唯一凭证。这里仅模拟一次重签，不生成真实签名 URL，也不请求后端。
        </p>
        <dl>
          <dt>原始地址</dt>
          <dd><code>{{ demo.hotlink.rawUrl }}</code></dd>
          <dt>示例 Origin</dt>
          <dd>{{ demo.hotlink.origin }}</dd>
          <dt>假签名字段</dt>
          <dd>{{ state.hotlink === 'raw' ? '未签名' : demo.hotlink.signature }}</dd>
        </dl>
        <p role="status" aria-live="polite" aria-label="防盗链状态">{{ demo.hotlink.states[state.hotlink] }}</p>
        <div class="actions">
          <button v-if="state.hotlink === 'raw'" type="button" class="btn-secondary" @click="state.hotlink = 'signed'">模拟签名</button>
          <template v-else-if="state.hotlink === 'signed'">
            <button type="button" class="btn-secondary" @click="state.hotlink = 'forbidden'">模拟 403 拒绝</button>
            <button type="button" class="btn-secondary" @click="state.hotlink = 'expired'">模拟签名过期</button>
          </template>
          <button v-else-if="canResign" type="button" class="btn-secondary" @click="resignOnce">模拟一次重签</button>
          <template v-else-if="state.hotlink === 'resignOnce'">
            <button type="button" class="btn-secondary" @click="state.hotlink = 'restored'">模拟恢复</button>
            <button type="button" class="btn-secondary" @click="state.hotlink = 'retryExhausted'">模拟重试耗尽</button>
          </template>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.qr-preview {
  display: grid;
  place-items: center;
  width: min(100%, 188px);
  aspect-ratio: 1;
  margin-inline: auto;
  border-radius: 14px;
  overflow: hidden;
  background: var(--surface-2);
}

dl, [role="status"] {
  background: var(--surface-2);
  border-radius: 14px;
  padding: 12px;
  font-size: 13px;
  overflow-wrap: anywhere;
}

dt {
  color: var(--text-2);
}

dd + dt {
  margin-top: 12px;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

@media (max-width: 767px) {
  button { min-height: 44px; }
}
</style>
