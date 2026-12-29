import { computed, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import api from '@/utils/api'

// 名单仅保留在当前页面，切换账号时丢弃旧请求的结果。
export function usePriorityBoosters(enabled) {
  const auth = useAuthStore()
  const members = ref([])
  const busy = ref(false)
  const ready = ref(false)
  const error = ref('')
  const ids = computed(() => new Set(members.value.map(item => item.id)))
  let epoch = 0

  async function load() {
    const seq = ++epoch
    ready.value = false
    error.value = ''
    members.value = []
    busy.value = Boolean(enabled.value)
    if (!enabled.value) return
    try {
      const { data } = await api.get('/priority-boosters')
      if (seq !== epoch) return
      members.value = data
      ready.value = true
    } catch (err) {
      if (seq === epoch) error.value = err.message || '优先名单加载失败'
    } finally {
      if (seq === epoch) busy.value = false
    }
  }

  function forget(id) {
    members.value = members.value.filter(item => item.id !== Number(id))
  }

  async function toggle(id) {
    if (!ready.value || busy.value) return false
    const seq = epoch
    const remove = ids.value.has(id)
    busy.value = true
    error.value = ''
    try {
      if (remove) {
        await api.delete(`/priority-boosters/${id}`)
        if (seq === epoch) forget(id)
      } else {
        const { data } = await api.post('/priority-boosters', { user_id: id })
        if (seq === epoch) members.value.unshift(data)
      }
      return seq === epoch
    } catch (err) {
      if (seq === epoch) error.value = err.message || '优先名单更新失败'
      return false
    } finally {
      if (seq === epoch) busy.value = false
    }
  }

  watch([() => auth.user?.id, enabled], load, { immediate: true })
  return { members, busy, ready, error, ids, toggle, forget, load }
}
