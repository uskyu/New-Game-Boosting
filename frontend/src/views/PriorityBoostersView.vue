<script setup>
import { computed, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useBlacklistStore } from '@/stores/blacklist'
import { usePriorityBoosters } from '@/composables/usePriorityBoosters'

const auth = useAuthStore()
const search = useBlacklistStore()
const { members, busy, ready, error, ids, toggle, load } = usePriorityBoosters(computed(() => auth.canPublish))
const keyword = ref('')
const match = ref(null)
const lookupError = ref('')
const filter = ref('')
const shown = computed(() => members.value.filter(item => item.username.toLowerCase().includes(filter.value.trim().toLowerCase())))

watch([keyword, () => auth.user?.id], () => {
  match.value = null
  lookupError.value = ''
})

async function lookup() {
  if (search.lookupLoading) return
  const term = keyword.value
  const owner = auth.user?.id
  const result = await search.lookup(term)
  if (keyword.value !== term || auth.user?.id !== owner) return
  match.value = result.data || null
  lookupError.value = result.error || ''
}
</script>

<template>
  <div class="page-shell mx-auto max-w-3xl space-y-4">
    <section class="surface-card p-4 sm:p-6">
      <div class="flex items-center justify-between gap-3">
        <h1 class="text-xl font-semibold text-ink-1">优先接单名单</h1>
        <router-link to="/profile" class="inline-flex min-h-11 items-center text-sm text-primary">返回我的</router-link>
      </div>
      <p class="mt-1 text-sm leading-6 text-ink-2">发单时填写优先秒数，名单内打手可提前看到订单并免等待接单。增删即时生效，拉黑会同时移出名单。</p>
      <form class="mt-4 flex gap-2" @submit.prevent="lookup">
        <input v-model.trim="keyword" class="input min-w-0 flex-1" maxlength="255" placeholder="完整用户名或登录邮箱" aria-label="查找打手" />
        <button class="btn-primary min-h-11 shrink-0" :disabled="!ready || search.lookupLoading || !keyword">{{ search.lookupLoading ? '查找中…' : '查找' }}</button>
      </form>
      <p v-if="lookupError" role="alert" class="message-error mt-2">{{ lookupError }}</p>
      <div v-if="match" class="mt-3 flex items-center justify-between gap-2 rounded-tile bg-primary-soft px-3 py-1">
        <span class="min-w-0 break-all font-medium text-ink-1">{{ match.username }}</span>
        <button class="min-h-11 shrink-0 text-sm text-primary" :disabled="busy || !ready || ids.has(match.id)" @click="toggle(match.id)">{{ ids.has(match.id) ? '已在名单' : '添加优先' }}</button>
      </div>
    </section>
    <section class="surface-card p-4 sm:p-6">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 class="font-semibold text-ink-1">我的名单 · {{ members.length }}</h2>
        <input v-if="members.length" v-model="filter" class="input !w-40" placeholder="筛选名单" aria-label="筛选名单" />
      </div>
      <p v-if="error" role="alert" class="message-error mt-3">{{ error }} <button v-if="!ready" class="text-primary" @click="load">重试</button></p>
      <p v-else-if="busy && !ready" class="mt-4 text-sm text-ink-2">正在读取名单…</p>
      <p v-else-if="!shown.length" class="mt-4 text-sm text-ink-2">{{ members.length ? '没有匹配的打手' : '还没有优先打手，也可以在订单详情的打手旁添加。' }}</p>
      <div v-for="item in shown" :key="item.id" class="mt-2 flex items-center justify-between gap-3 border-t border-line-1 pt-2">
        <router-link :to="`/booster/${item.id}`" class="min-w-0 break-all font-medium text-ink-1">{{ item.username }}</router-link>
        <button class="min-h-11 shrink-0 px-3 text-sm text-danger" :disabled="busy" @click="toggle(item.id)">移出名单</button>
      </div>
    </section>
  </div>
</template>
