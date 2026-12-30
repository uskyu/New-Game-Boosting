<script setup>
import { computed, reactive } from 'vue'
import AdminFeatureSwitch from './AdminFeatureSwitch.vue'

defineProps({
  name: { type: String, required: true },
  qrUrl: { type: String, default: '' },
})
const alipayEnabled = defineModel('alipayEnabled', { type: Boolean, required: true })
const alipayMode = defineModel('alipayMode', { type: String, required: true })
const wxpayEnabled = defineModel('wxpayEnabled', { type: Boolean, required: true })
const wxpayMode = defineModel('wxpayMode', { type: String, required: true })

const channels = reactive([
  { id: 'alipay', label: '支付宝', enabled: alipayEnabled, mode: alipayMode },
  { id: 'wxpay', label: '微信支付', enabled: wxpayEnabled, mode: wxpayMode },
])
const modes = { QR: '站内支付', REDIRECT: '外部跳转' }
const hasQr = computed(() => channels.some(channel => channel.enabled && channel.mode === 'QR'))
</script>

<template>
  <fieldset class="min-w-0 max-w-2xl sm:col-span-2">
    <legend class="label">支付渠道</legend>
    <div class="divide-y divide-line-1 border-y border-line-1">
      <div v-for="channel in channels" :key="channel.id"
        class="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 py-2">
        <div class="flex min-w-0 flex-[1_1_12rem] items-center justify-between gap-3 sm:justify-start sm:gap-5">
          <span class="flex items-center gap-2 whitespace-nowrap text-sm font-medium text-ink-1 sm:min-w-[5.5rem]">
            <svg v-if="channel.id === 'alipay'" aria-hidden="true" viewBox="0 0 24 24" class="h-6 w-6 text-primary" fill="currentColor">
              <rect width="24" height="24" rx="5.5" />
              <path class="fill-white" fill-rule="evenodd" d="M10.8 3.4h2.4v2.8h5.6v1.2h-5.6v2.2h4.6a19 19 0 0 1-2.5 5.1c3.2 1.1 6.3 1.8 8.7 2.2v2.8c-3.3-1-6.7-2.3-9.9-3.7-2.1 2.5-4.4 4-7.3 4C4 20 2 18.5 2 16.3s2-3.8 4.9-3.8c2.1 0 4.2.7 6.4 1.5.6-1 1.1-2.1 1.4-3.2H5.9V9.6h4.9V7.4H4.7V6.2h6.1zM6.6 14c-1.9 0-3.2.9-3.2 2.2 0 1.4 1.3 2.3 3.3 2.3 2.2 0 4.2-1.3 5.6-3.2-2.1-.9-4-1.3-5.7-1.3Z" />
            </svg>
            <svg v-else aria-hidden="true" viewBox="0 0 24 24" class="h-6 w-6 text-success" fill="currentColor">
              <rect width="24" height="24" rx="5.5" />
              <path class="fill-white" d="M12 4C6.9 4 2.8 7.4 2.8 11.6c0 2.4 1.3 4.5 3.5 5.9l-.8 2.9 3.3-1.7c1 .3 2.1.5 3.2.5 5.1 0 9.2-3.4 9.2-7.6 0-1.1-.3-2.2-.9-3.1l-8.6 6.3a1.1 1.1 0 0 1-1.6-.4L7.6 9.9c-.2-.3.1-.5.4-.4l3.4 1.8 8.2-3.8C18 5.4 15.2 4 12 4Z" />
            </svg>
            {{ channel.label }}
          </span>
          <AdminFeatureSwitch :label="`启用${channel.label}`" :enabled="channel.enabled"
            class="rounded-control whitespace-nowrap focus-visible:ring-2 focus-visible:ring-primary"
            @change="channel.enabled = $event" />
        </div>

        <div role="radiogroup" :aria-label="`${channel.label}收银台模式`" :aria-describedby="`payment-hint-${name}`"
          class="grid w-full min-w-0 grid-cols-2 gap-1 rounded-field bg-surface-3 p-1 sm:w-56">
          <label v-for="(label, mode) in modes" :key="mode" class="relative min-w-0">
            <input type="radio" class="peer sr-only" :name="`${channel.id}-mode-${name}`" :value="mode"
              :checked="channel.enabled && channel.mode === mode" :disabled="!channel.enabled || (mode === 'QR' && !qrUrl)"
              @change="channel.mode = mode" />
            <span class="flex min-h-11 items-center justify-center gap-1 whitespace-nowrap rounded-action text-[13px] font-medium text-ink-2 transition-colors peer-enabled:cursor-pointer peer-enabled:hover:text-ink-1 peer-checked:bg-surface peer-checked:text-ink-1 peer-checked:shadow-sm peer-focus-visible:ring-2 peer-focus-visible:ring-primary peer-disabled:cursor-not-allowed peer-disabled:opacity-60 sm:min-h-[34px]">
              <svg v-if="channel.enabled && channel.mode === mode" aria-hidden="true" viewBox="0 0 16 16" fill="none"
                class="h-4 w-4 shrink-0 text-primary" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="m3 8 3.2 3.2L13 4.5" />
              </svg>
              {{ label }}
            </span>
          </label>
        </div>
      </div>
    </div>
    <div :id="`payment-hint-${name}`" class="mt-2 text-xs leading-5 text-ink-2">
      <p v-if="!alipayEnabled && !wxpayEnabled" role="alert" class="text-danger">请至少启用一种支付渠道。</p>
      <p v-else-if="!qrUrl" role="status" :class="{ 'text-danger': hasQr }">
        站内支付仅支持已适配的易支付网关，提交和查询地址须属于同一通道。<template v-if="hasQr">请核对地址或手动选择外部跳转。</template>
      </p>
      <template v-else>
        <p>仅对新订单生效。取码失败不会自动跳转。</p>
        <details v-if="hasQr" class="mt-1">
          <summary class="w-fit cursor-pointer font-medium text-primary">查看站内支付要求</summary>
          <p>请确认服务商已开通所选渠道，并能返回对应的官方付款码。</p>
          <p class="break-all font-mono">{{ qrUrl }}</p>
        </details>
      </template>
    </div>
  </fieldset>
</template>
