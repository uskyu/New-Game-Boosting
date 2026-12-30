<script setup>
defineProps({
  modelValue: { type: String, required: true },
  supported: Boolean,
  name: { type: String, required: true },
})
defineEmits(['update:modelValue'])
</script>

<template>
  <fieldset class="min-w-0 sm:col-span-2">
    <legend class="label">支付宝收银台</legend>
    <div class="grid grid-cols-2 gap-2">
      <label v-for="(label, mode) in { REDIRECT: '外部跳转', QR: '站内二维码' }" :key="mode"
        class="flex min-h-11 cursor-pointer items-center justify-center gap-2 rounded-tile border px-2 text-sm focus-within:ring-2 focus-within:ring-primary"
        :class="[modelValue === mode ? 'border-primary bg-primary-soft text-primary' : 'border-line-1 text-ink-2',
          { 'cursor-not-allowed opacity-60': mode === 'QR' && !supported }]">
        <input type="radio" :name="name" :value="mode" :checked="modelValue === mode" class="accent-primary"
          :disabled="mode === 'QR' && !supported" @change="$emit('update:modelValue', mode)" />
        {{ label }}
      </label>
    </div>
    <p class="mt-1.5 text-xs leading-5" :class="!supported && modelValue === 'QR' ? 'text-danger' : 'text-ink-2'">
      <template v-if="!supported">站内二维码仅支持已适配的易支付地址，须启用支付宝并使用同一网关的查单接口。</template>
      <template v-else>保存后只影响新支付宝订单。微信仍走外部跳转；取码失败不会自动切换模式。</template>
    </p>
  </fieldset>
</template>
