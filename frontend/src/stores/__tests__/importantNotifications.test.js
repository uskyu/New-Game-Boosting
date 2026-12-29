import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { useNotificationsStore } from '@/stores/notifications'
import { useAuthStore } from '@/stores/auth'
import api from '@/utils/api'

vi.mock('@/utils/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }))
let pinia
beforeEach(() => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() })
  pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.setTokens('test-access', 'test-refresh')
  auth.setUser({ id: 1, role: 'BOOSTER' })
})
afterEach(() => {
  disposePinia(pinia)
  vi.resetAllMocks()
  vi.unstubAllGlobals()
})

it('keeps new after-sales out of ordinary notifications and tracks reads independently', async () => {
  const store = useNotificationsStore()
  api.get.mockResolvedValueOnce({ data: { items: [], total: 0 } })
  await store.fetchNotifications({ channel: 'normal' })
  const important = { id: 31, type: 'AFTERSALES_CREATED', is_read: false }
  const standard = { id: 32, type: 'AFTERSALES_RESOLVED', is_read: false }
  expect(store.handleRealtimeNotification(important)).toBe(true)
  expect(store.handleRealtimeNotification(important)).toBe(false)
  store.handleRealtimeNotification(standard)
  expect(store.notifications.map(n => n.id)).toEqual([32])
  expect([store.normalCount, store.importantCount, store.unreadCount]).toEqual([1, 1, 2])
  api.get.mockResolvedValueOnce({ data: { count: 1, important_count: 1 } })
  await store.markAllRead('normal')
  expect(api.post).toHaveBeenCalledWith('/notifications/read-all', null, { params: { channel: 'normal' } })
  expect([store.normalCount, store.importantCount, store.unreadCount]).toEqual([0, 1, 1])
  api.get.mockResolvedValueOnce({ data: { items: [important], total: 1 } })
  await store.fetchNotifications({ channel: 'important', unreadOnly: true })
  await store.markRead(31)
  expect(store.notifications).toHaveLength(0)
  expect(store.unreadCount).toBe(0)
  expect(store.importantCount).toBe(0)
})

it('ignores late results after switching tabs and after signing out', async () => {
  const store = useNotificationsStore()
  let respond
  api.get.mockImplementationOnce(() => new Promise(resolve => { respond = resolve }))
  const old = store.fetchNotifications({ channel: 'normal' })
  api.get.mockResolvedValueOnce({ data: { items: [], total: 0 } })
  await store.fetchNotifications({ channel: 'important' })
  store.handleRealtimeNotification({ id: 4, type: 'AFTERSALES_CREATED' })
  respond({ data: { items: [{ id: 3, type: 'ORDER_ACCEPTED' }], total: 1 } })
  expect((await old).stale).toBe(true)
  expect(store.notifications.map(n => n.id)).toEqual([4])
  store.resetState()
  expect(store.importantCount).toBe(0)
  expect(store.notifications).toEqual([])
})
