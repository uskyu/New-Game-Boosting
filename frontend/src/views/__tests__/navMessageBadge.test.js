import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const appSource = readFileSync(new URL('../../App.vue', import.meta.url), 'utf8')

describe('navigation message badge', () => {
  it('includes important after-sales unread without surfacing ordinary notifications', () => {
    expect(appSource).toContain(
      "const importantUnread = computed(() => Number(notificationsStore.importantCount || 0))",
    )
    expect(appSource).toContain(
      'const messageBadge = computed(() => unreadTotal.value + importantUnread.value)',
    )
    expect(appSource).not.toContain('notificationsStore.unreadCount')
  })

  it('uses the combined badge on desktop and mobile message entries', () => {
    const usages = appSource.match(/badge: messageBadge\.value/g) || []
    expect(usages).toHaveLength(2)
  })
})
