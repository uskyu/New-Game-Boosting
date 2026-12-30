import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AdminPaymentSettings from '../AdminPaymentSettings.vue'
import PaymentChannelModes from '../PaymentChannelModes.vue'

const store = vi.hoisted(() => ({
  createPaymentGateway: vi.fn(),
  updatePaymentGateway: vi.fn(),
  fetchPaymentSettings: vi.fn(),
}))
vi.mock('@/stores/wallet', () => ({ useWalletStore: () => store }))

const mazfu = 'https://www.mazfu.com/xpay/epay'
const kpt = 'https://api.kpt5.com/xpay/epay'
const gateway = { id: 12, name: '测试网关', merchant_id: 'test', submit_url: mazfu }

// Node 环境直接渲染设置页，注入接口返回的网关，不启动浏览器或发起请求。
async function renderSettings(...gateways) {
  let view
  const app = createSSRApp({
    ...AdminPaymentSettings,
    setup(props, context) {
      view = AdminPaymentSettings.setup(props, context)
      view.applyGateways(gateways)
      return view
    },
  })
  const html = await renderToString(app)
  return { view, html }
}

function radio(html, name, value) {
  return html.match(new RegExp(`<input [^>]*name="${name}"[^>]*value="${value}"[^>]*>`))?.[0]
}

beforeEach(() => vi.resetAllMocks())

describe('后台支付渠道', () => {
  it('新建与旧数据默认跳转，网关和渠道各有独立单选组，摘要回显各自模式', async () => {
    const { html } = await renderSettings(gateway, { ...gateway, id: 13, wxpay_mode: 'QR' })
    for (const channel of ['alipay', 'wxpay']) {
      expect(radio(html, `${channel}-mode-new`, 'REDIRECT')).toContain('checked')
      expect(radio(html, `${channel}-mode-12`, 'REDIRECT')).toContain('checked')
    }
    expect(radio(html, 'alipay-mode-13', 'REDIRECT')).toContain('checked')
    expect(radio(html, 'wxpay-mode-13', 'QR')).toContain('checked')
    expect(html).toContain('支付宝 · 外部跳转')
    expect(html).toContain('微信支付 · 站内支付')
    expect(html).toContain(`${mazfu}/mapi.php`)
    expect(html).toContain('取码失败不会自动跳转')
  })

  it('控件的开关和模式变更只写回对应渠道及网关草稿', async () => {
    const panels = {}
    const setup = PaymentChannelModes.setup
    const spy = vi.spyOn(PaymentChannelModes, 'setup').mockImplementation((props, context) => {
      const panel = setup(props, context)
      panels[props.name] = panel.channels
      return panel
    })
    try {
      const { view } = await renderSettings({ ...gateway, alipay_enabled: false })
      const [alipay, wxpay] = panels[12]
      alipay.enabled = true
      wxpay.mode = 'QR'
      panels.new[1].enabled = false
      expect(view.drafts[12]).toMatchObject({
        alipay_enabled: true, alipay_mode: 'REDIRECT', wxpay_enabled: true, wxpay_mode: 'QR',
      })
      expect(view.newGateway).toMatchObject({ wxpay_enabled: false, wxpay_mode: 'REDIRECT' })
    } finally {
      spy.mockRestore()
    }
  })

  it.each([mazfu, kpt])('支付宝停用时，微信仍可在 %s 独立取码并创建网关', async (base) => {
    const { view, html } = await renderSettings({ ...gateway, submit_url: base, alipay_enabled: false, wxpay_mode: 'QR' })
    const toggle = html.match(/<button [^>]*aria-label="启用支付宝"[^>]*>/)?.[0]
    expect(toggle).toContain('aria-checked="false"')
    expect(toggle).not.toMatch(/\sdisabled[ =>]/)
    expect(radio(html, 'alipay-mode-12', 'REDIRECT')).toContain('disabled')
    expect(radio(html, 'wxpay-mode-12', 'QR')).not.toContain('disabled')
    expect(html).toContain(`${base}/mapi.php`)

    Object.assign(view.newGateway, view.drafts[12], { secret_key: 'test', alipay_mode: 'QR' })
    store.createPaymentGateway.mockResolvedValue({ success: true })
    store.fetchPaymentSettings.mockResolvedValue({ success: true, data: { gateways: [] } })
    await view.createGateway()
    expect(store.createPaymentGateway).toHaveBeenCalledWith(expect.objectContaining({
      alipay_enabled: false, alipay_mode: 'REDIRECT', wxpay_enabled: true, wxpay_mode: 'QR',
    }))
    expect(view.newGateway).toMatchObject({ alipay_enabled: true, alipay_mode: 'REDIRECT', wxpay_mode: 'REDIRECT' })
  })

  it('编辑时停用微信可保存，重新启用后可独立选回站内，不覆盖密钥', async () => {
    const { view } = await renderSettings({ ...gateway, alipay_mode: 'QR', wxpay_mode: 'QR' })
    store.updatePaymentGateway.mockImplementation(async (id, data) => ({ success: true, data: { id, ...data } }))
    view.drafts[12].wxpay_enabled = false
    await view.saveGateway(gateway)
    const [, payload] = store.updatePaymentGateway.mock.calls[0]
    expect(payload).toMatchObject({ alipay_mode: 'QR', wxpay_enabled: false, wxpay_mode: 'REDIRECT' })
    expect(payload).not.toHaveProperty('secret_key')
    expect(view.drafts[12]).toMatchObject({ wxpay_enabled: false, wxpay_mode: 'REDIRECT' })
    Object.assign(view.drafts[12], { wxpay_enabled: true, wxpay_mode: 'QR', alipay_mode: 'REDIRECT' })
    await view.saveGateway(gateway)
    expect(store.updatePaymentGateway).toHaveBeenLastCalledWith(12, expect.objectContaining({
      alipay_mode: 'REDIRECT', wxpay_enabled: true, wxpay_mode: 'QR',
    }))
  })

  it('不支持或跨网关查询时禁选站内、保留原选择并阻止保存；仍须至少启用一条渠道', async () => {
    const { view, html } = await renderSettings({ ...gateway, query_url: `${kpt}/api.php`, wxpay_mode: 'QR' })
    expect(radio(html, 'alipay-mode-12', 'QR')).toContain('disabled')
    expect(radio(html, 'wxpay-mode-12', 'QR')).toContain('disabled')
    expect(radio(html, 'wxpay-mode-12', 'REDIRECT')).not.toContain('disabled')
    expect(html).toContain('请核对地址或手动选择外部跳转')
    await view.saveGateway(gateway)
    expect(view.drafts[12].wxpay_mode).toBe('QR')
    expect(view.notice.value.text).toContain('不支持站内支付')
    Object.assign(view.drafts[12], { alipay_enabled: false, wxpay_enabled: false })
    await view.saveGateway(gateway)
    expect(view.notice.value.text).toContain('至少启用一种支付渠道')
    expect(store.updatePaymentGateway).not.toHaveBeenCalled()
  })

  it('任意标准易支付地址都可推导取码入口；跨网关查询被拒，保存失败不降级', async () => {
    const { view } = await renderSettings({ ...gateway, alipay_mode: 'QR', wxpay_mode: 'QR' })
    const draft = view.drafts[12]
    const url = patch => view.resolveQrEndpoint({ ...draft, ...patch })
    expect(url({ submit_url: 'https://example.test/xpay/epay', append_submit_php: true })).toBe('https://example.test/xpay/epay/mapi.php')
    expect(url({ submit_url: `${kpt}/submit`, append_submit_php: true })).toBe(`${kpt}/mapi.php`)
    expect(url({ submit_url: `${kpt}/submit.php`, append_submit_php: false })).toBe('')
    expect(url({ submit_url: `${kpt}/submit.php`, append_submit_php: false, query_url: `${kpt}/api.php` })).toBe(`${kpt}/mapi.php`)
    expect(url({ submit_url: `${kpt}/submit.php`, append_submit_php: false, query_url: 'https://other.test/api.php' })).toBe('')
    expect(url({ query_url: mazfu })).toBe(`${mazfu}/mapi.php`)
    store.updatePaymentGateway.mockResolvedValue({ success: false, error: '配置未保存' })
    await view.saveGateway(gateway)
    expect(view.notice.value.text).toBe('配置未保存')
    expect(view.drafts[12]).toMatchObject({ alipay_mode: 'QR', wxpay_mode: 'QR' })
  })

  it('只填域名和任意第三方网关可保存，无需固定支付商路径', async () => {
    const { view } = await renderSettings({ ...gateway, submit_url: 'https://pay.third.test/', append_submit_php: true })
    view.drafts[12].name = '第三方'
    view.drafts[12].submit_url = 'https://pay.third.test/'
    view.drafts[12].append_submit_php = true
    store.updatePaymentGateway.mockResolvedValue({ success: true, data: { ...view.drafts[12], id: 12 } })
    await view.saveGateway(gateway)
    expect(store.updatePaymentGateway).toHaveBeenCalledWith(12, expect.objectContaining({
      submit_url: 'https://pay.third.test/', append_submit_php: true,
    }))
  })
})
