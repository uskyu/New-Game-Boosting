import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createRechargeFlow, rechargeWindow } from '../rechargePayment'

const now = Date.parse('2026-12-27T16:00:00Z')
const order = {
  trade_no: 'RCG123', amount: '6.50', payable_amount: null, payment_method: 'alipay', status: 'PENDING',
  expires_at: '2026-12-27T16:01:00Z', can_pay: true,
}
const purchase = {
  ...order, attempt_id: 'a'.repeat(32), pay_url: 'https://cashier.example/submit.php',
  params: {
    out_trade_no: 'gateway-order-1', pid: '0123', money: '6.50', type: 'alipay', name: '充值 6.50 元',
    sign_type: 'MD5', sign: 'test-signature', notify_url: 'https://example.test/notify', return_url: 'https://example.test/wallet',
  },
}
const ok = data => ({ success: true, data })
let flow, store, onCreated, refresh, submit, forms, session

function mount(userId = 1) {
  flow = createRechargeFlow({ store, userId, onCreated, refresh })
  return flow.mount()
}

function visibility(hidden) {
  document.hidden = hidden
  document.dispatchEvent(new Event('visibilitychange'))
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(now)
  session = new Map()
  vi.stubGlobal('sessionStorage', {
    getItem: key => session.get(key), setItem: (key, value) => session.set(key, value), removeItem: key => session.delete(key),
  })
  forms = []
  submit = vi.fn()
  vi.stubGlobal('window', new EventTarget())
  vi.stubGlobal('document', Object.assign(new EventTarget(), {
    hidden: false,
    body: { appendChild: form => forms.push(form) },
    createElement: tag => tag === 'form' ? {
      fields: {},
      appendChild(input) { this.fields[input.name] = input.value },
      submit,
      remove() { forms = forms.filter(form => form !== this) },
    } : {},
  }))
  store = {
    createRecharge: vi.fn().mockResolvedValue(ok(purchase)),
    checkRecharge: vi.fn().mockResolvedValue(ok(order)),
    resumeRecharge: vi.fn().mockResolvedValue(ok(purchase)),
    reportRechargeEvent: vi.fn().mockResolvedValue(true),
  }
  onCreated = vi.fn()
  refresh = vi.fn()
  mount()
})

afterEach(() => {
  flow.dispose()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('钱包充值的当前页 POST 和诊断', () => {
  it('钱包模板和脚本能一起编译', () => {
    const source = readFileSync(new URL('../../views/WalletView.vue', import.meta.url), 'utf8')
    const { descriptor, errors } = parse(source)
    expect(errors).toEqual([])
    compileScript(descriptor, { id: 'wallet', inlineTemplate: true })
  })

  it('只建一单，立即交给列表展示，前台停留 8 秒后才回收表单并提示', async () => {
    await Promise.all([flow.create(6.5, 'alipay'), flow.create(6.5, 'alipay')])
    expect(store.createRecharge).toHaveBeenCalledTimes(1)
    expect(store.createRecharge).toHaveBeenCalledWith(6.5, 'alipay')
    expect(onCreated).toHaveBeenCalledWith(order)
    expect(onCreated.mock.invocationCallOrder[0]).toBeLessThan(submit.mock.invocationCallOrder[0])
    expect(forms).toHaveLength(1)
    expect(forms[0]).toMatchObject({ method: 'POST', target: '_self', hidden: true, action: purchase.pay_url, fields: purchase.params })
    expect(submit).toHaveBeenCalledOnce()
    await flow.query(order, true)
    expect(store.resumeRecharge).not.toHaveBeenCalled()
    vi.advanceTimersByTime(7999)
    expect(forms).toHaveLength(1)
    expect(flow.notice.value).toBeNull()
    vi.advanceTimersByTime(1)
    expect(flow.notice.value).toMatchObject({ tradeNo: order.trade_no, code: 'PAY-003' })
    expect(flow.notice.value.text).not.toContain('被拦截')
    expect(flow.row(order).payLabel).toBe('立即支付')
    expect(forms).toHaveLength(0)
    expect(flow.action.value).toBeNull()
    expect(store.reportRechargeEvent.mock.calls).toEqual([
      [order.trade_no, 'SUBMIT', purchase.attempt_id], [order.trade_no, 'TIMEOUT', purchase.attempt_id],
    ])
    expect(session.size).toBe(0)
  })

  it.each([{ params: null }, { params: {} }, { params: { ...purchase.params, sign: '' } }, { pay_url: 'not-a-gateway' }])(
    '参数异常仍可找到本站订单且不发起跳转：%o', async patch => {
      store.createRecharge.mockResolvedValue(ok({ ...purchase, ...patch }))
      await flow.create(6.5, 'alipay')
      expect(onCreated).toHaveBeenCalledWith(order)
      expect(flow.notice.value.code).toBe('PAY-002')
      expect(submit).not.toHaveBeenCalled()
      expect(store.reportRechargeEvent).toHaveBeenCalledWith(order.trade_no, 'INVALID_PARAMS', purchase.attempt_id)
    },
  )

  it('无本站单号不能猜测为网关单号，也不会提交或上报给错误的订单', async () => {
    store.createRecharge.mockResolvedValue(ok({ ...purchase, trade_no: null }))
    await flow.create(6.5, 'alipay')
    expect(onCreated).toHaveBeenCalledWith(null)
    expect(flow.notice.value.code).toBe('PAY-002')
    expect(submit).not.toHaveBeenCalled()
    expect(store.reportRechargeEvent).not.toHaveBeenCalled()
  })

  it('提交抛错与上报失败都不会卡死，且不会泄露异常或自动重试', async () => {
    submit.mockImplementation(() => { throw new Error('test-signature') })
    store.reportRechargeEvent.mockRejectedValue(new Error('offline'))
    await flow.create(6.5, 'alipay')
    vi.advanceTimersByTime(10000)
    expect(forms).toHaveLength(0)
    expect(flow.action.value).toBeNull()
    expect(flow.notice.value.code).toBe('PAY-004')
    expect(flow.notice.value.text).not.toContain('test-signature')
    expect(store.reportRechargeEvent.mock.calls).toEqual([[order.trade_no, 'SUBMIT_ERROR', purchase.attempt_id]])
    expect(submit).toHaveBeenCalledOnce()
  })

  it('建单异常与限频区分提示，两者均不自动再建单', async () => {
    store.createRecharge.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ success: false, code: 'PAY-008' })
    expect(await flow.create(6.5, 'alipay')).toContain('PAY-001')
    expect(await flow.create(6.5, 'alipay')).toContain('PAY-008')
    expect(store.createRecharge).toHaveBeenCalledTimes(2)
    expect(onCreated).not.toHaveBeenCalled()
    expect(flow.action.value).toBeNull()
  })
})

describe('离开钱包、返回和过时结果', () => {
  it('切后台再返回只刷新一次，BFCache 与可见性事件不重复记，不报超时', async () => {
    await flow.create(6.5, 'alipay')
    visibility(true)
    window.dispatchEvent(new Event('pagehide'))
    expect(forms).toHaveLength(0)
    vi.advanceTimersByTime(15000)
    visibility(false)
    window.dispatchEvent(new Event('pageshow'))
    expect(refresh).toHaveBeenCalledOnce()
    expect(flow.notice.value).toBeNull()
    expect(session.size).toBe(0)
    expect(store.reportRechargeEvent.mock.calls).toEqual(
      ['SUBMIT', 'PAGEHIDE', 'RETURN'].map(event => [order.trade_no, event, purchase.attempt_id]),
    )
    flow.dispose()
    visibility(true)
    visibility(false)
    expect(refresh).toHaveBeenCalledOnce()
  })

  it('整页回跳只带单号、尝试标识和时间，按用户隔离且单次消费', async () => {
    await flow.create(6.5, 'alipay')
    window.dispatchEvent(new Event('pagehide'))
    expect(JSON.parse([...session.values()][0])).toEqual({ tradeNo: order.trade_no, attemptId: purchase.attempt_id, at: now })
    flow.dispose()
    expect(mount(2)).toBeUndefined()
    flow.dispose()
    expect(mount()).toBe(order.trade_no)
    expect(store.reportRechargeEvent).toHaveBeenLastCalledWith(order.trade_no, 'RETURN', purchase.attempt_id)
    flow.dispose()
    expect(mount()).toBeUndefined()
    expect(submit).toHaveBeenCalledOnce()
  })

  it('回跳时用户信息晚到，确认身份后仍可定位订单并继续操作', async () => {
    await flow.create(6.5, 'alipay')
    window.dispatchEvent(new Event('pagehide'))
    flow.dispose()
    expect(mount(null)).toBeUndefined()
    expect(flow.mount(1)).toBe(order.trade_no)
    expect(flow.mount(1)).toBeUndefined()
    await flow.query(order)
    expect(store.checkRecharge).toHaveBeenCalledOnce()
  })

  it('回跳标记过期后不再定位该单，也不上报 RETURN', async () => {
    await flow.create(6.5, 'alipay')
    window.dispatchEvent(new Event('pagehide'))
    flow.dispose()
    vi.advanceTimersByTime(31 * 60_000)
    expect(mount()).toBeUndefined()
    expect(session.size).toBe(0)
    expect(store.reportRechargeEvent).toHaveBeenCalledTimes(2)
  })

  it('创建期间切后台仍保留新单但不突然跳转；卸载后不再响应建单结果', async () => {
    const first = flow.create(6.5, 'alipay')
    visibility(true)
    visibility(false)
    await first
    expect(onCreated).toHaveBeenCalledWith(order)
    const second = flow.create(6.5, 'alipay')
    flow.dispose()
    await second
    expect(onCreated).toHaveBeenCalledOnce()
    expect(submit).not.toHaveBeenCalled()
  })

  it('在途续付遇到离页或列表先确认到账时抛弃旧结果', async () => {
    const pending = flow.query(order, true)
    visibility(true)
    visibility(false)
    await pending
    const next = flow.query(order, true)
    flow.reconcile([{ ...order, status: 'SUCCESS' }])
    await next
    expect(submit).not.toHaveBeenCalled()
    expect(flow.action.value).toBeNull()
  })
})

describe('充值记录查单、续付与截止时间', () => {
  it('检查不打开收银台；续付仅调用一次 resume，使用同一本站订单的新网关单号和尝试标识', async () => {
    store.checkRecharge.mockResolvedValue(ok(purchase))
    await flow.query(order)
    expect(submit).not.toHaveBeenCalled()
    const next = { ...purchase, attempt_id: 'b'.repeat(32), params: { ...purchase.params, out_trade_no: 'gateway-order-2' } }
    store.resumeRecharge.mockResolvedValue(ok(next))
    await Promise.all([flow.query(order, true), flow.query(order, true)])
    expect(store.checkRecharge).toHaveBeenCalledOnce()
    expect(store.resumeRecharge.mock.calls).toEqual([[order.trade_no]])
    expect(store.createRecharge).not.toHaveBeenCalled()
    expect(forms[0].fields).toEqual(next.params)
    expect(store.reportRechargeEvent).toHaveBeenCalledWith(order.trade_no, 'SUBMIT', next.attempt_id)
    flow.dispose()
    vi.advanceTimersByTime(9000)
    expect(forms).toHaveLength(0)
    expect(store.reportRechargeEvent).toHaveBeenCalledOnce()
  })

  it.each(['SUCCESS', 'FAILED', 'CLOSED'])('查单发现终态 %s，更新展示、刷新余额而不提交', async status => {
    store.resumeRecharge.mockResolvedValue(ok({ ...purchase, status }))
    await flow.query(order, true)
    expect(flow.row(order)).toMatchObject({ trade_no: order.trade_no, status, canPay: false })
    await flow.query(order, true)
    expect(store.resumeRecharge).toHaveBeenCalledOnce()
    expect(refresh).toHaveBeenCalledOnce()
    expect(submit).not.toHaveBeenCalled()
  })

  it.each([
    [ok({ ...purchase, code: 'PAY-005' }), 'PAY-005'],
    [ok({ ...purchase, trade_no: 'different' }), 'PAY-005'],
    [ok({ ...purchase, can_pay: false }), 'PAY-005'],
    [ok({ ...purchase, expires_at: new Date(now).toISOString() }), 'PAY-006'],
    [ok({ ...purchase, params: null }), 'PAY-002'],
    [{ success: false, code: 'PAY-007' }, 'PAY-007'],
    [{ success: false, code: 'PAY-008' }, 'PAY-008'],
  ])('续付未获确认、参数缺失或通道限制时不提交（%s）', async (response, code) => {
    store.resumeRecharge.mockResolvedValue(response)
    await flow.query(order, true)
    expect(flow.notice.value.code).toBe(code)
    expect(submit).not.toHaveBeenCalled()
    expect(store.createRecharge).not.toHaveBeenCalled()
  })

  it('北京时间显示和倒计时使用同一截止点；过期只收起支付入口，仍可查单', async () => {
    const timing = rechargeWindow(order, now)
    expect(timing.deadline).toContain('00:01:00')
    expect(timing.countdown).toBe('01:00')
    expect(rechargeWindow(order, now + 59999).countdown).toBe('00:01')
    vi.advanceTimersByTime(60000)
    expect(rechargeWindow(order)).toMatchObject({ canPay: false, expired: true, countdown: '' })
    expect(order.status).toBe('PENDING')
    await flow.query(order, true)
    await flow.query(order)
    expect(store.resumeRecharge).not.toHaveBeenCalled()
    expect(store.checkRecharge).toHaveBeenCalledWith(order.trade_no)
  })

  it('无截止时间不推算过期；支付资格以服务端为准，终态不显示倒计时', () => {
    const legacy = { ...order, expires_at: null }
    expect(rechargeWindow(legacy)).toMatchObject({ canPay: true, expired: false, deadline: '', countdown: '' })
    expect(rechargeWindow({ ...legacy, can_pay: false }).canPay).toBe(false)
    expect(rechargeWindow({ ...order, expires_at: 'invalid' }).canPay).toBe(false)
    expect(rechargeWindow({ ...order, status: 'SUCCESS' })).toMatchObject({ canPay: false, expired: false, deadline: '', countdown: '' })
  })
})


describe('站内支付宝收银台', () => {
  const qr = {
    ...order, attempt_id: 'a'.repeat(32), checkout_mode: 'QR',
    qr_image: 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAE=',
  }

  it('微信站内创建、关闭、重开均保留微信支付渠道，不执行跳转', async () => {
    const wx = { ...qr, payment_method: 'wxpay' }
    store.createRecharge.mockResolvedValue(ok(wx))
    store.resumeRecharge.mockResolvedValue(ok(wx))
    await flow.create(6.5, 'wxpay')
    expect(flow.qr.value.payment_method).toBe('wxpay')
    expect(flow.qr.value.payable_amount).toBe(null)
    flow.closeQr()
    await flow.query({ ...order, payment_method: 'wxpay', checkout_mode: 'QR' }, true)
    expect(flow.qr.value.payment_method).toBe('wxpay')
    expect(flow.qr.value.payable_amount).toBe(null)
    expect(submit).not.toHaveBeenCalled()
  })

  it('金额不符的原单刷新后仍有明确提示，不能重付', async () => {
    const blocked = { ...order, checkout_mode: 'QR', checkout_warning: '本站 ¥10.00，上游 ¥10.02' }
    expect(flow.row(blocked).notice.text).toBe(blocked.checkout_warning)
    expect(flow.row(blocked).canPay).toBe(false)
    await flow.query(blocked, true)
    expect(store.resumeRecharge).not.toHaveBeenCalled()
    expect(flow.row({ ...blocked, status: 'SUCCESS' }).notice).toBeNull()
  })

  it('浮动应付金额随取码结果带入收银台且不丢失', async () => {
    const floated = { ...qr, payable_amount: '6.52' }
    store.createRecharge.mockResolvedValue(ok(floated))
    await flow.create(6.5, 'alipay')
    expect(flow.qr.value.payable_amount).toBe('6.52')
    expect(flow.qr.value.amount).toBe('6.50')
  })

  it('创建和重开都不提交表单；只显示本站图片，关闭后停止查询', async () => {
    store.createRecharge.mockResolvedValue(ok(qr))
    store.resumeRecharge.mockResolvedValue(ok(qr))
    await flow.create(6.5, 'alipay')
    expect(flow.qr.value.image).toBe(qr.qr_image)
    expect(onCreated.mock.calls[0][0]).not.toHaveProperty('qr_image')
    expect(session.size).toBe(0)
    flow.closeQr()
    await vi.advanceTimersByTimeAsync(12000)
    expect(store.checkRecharge).not.toHaveBeenCalled()
    await flow.query(order, true)
    expect(flow.qr.value.image).toBe(qr.qr_image)
    expect(store.resumeRecharge).toHaveBeenCalledOnce()
    expect(submit).not.toHaveBeenCalled()
  })

  it('自动核对到账只刷新一次，切后台暂停，前台恢复立即检查', async () => {
    store.createRecharge.mockResolvedValue(ok(qr))
    await flow.create(6.5, 'alipay')
    await vi.advanceTimersByTimeAsync(5000)
    expect(store.checkRecharge).toHaveBeenCalledOnce()
    visibility(true)
    await vi.advanceTimersByTimeAsync(11000)
    expect(store.checkRecharge).toHaveBeenCalledOnce()
    store.checkRecharge.mockResolvedValue(ok({ ...order, status: 'SUCCESS' }))
    visibility(false)
    await vi.advanceTimersByTimeAsync(20000)
    expect(flow.qr.value).toBeNull()
    expect(store.checkRecharge).toHaveBeenCalledTimes(2)
    expect(flow.row(order).status).toBe('SUCCESS')
    expect(store.resumeRecharge).not.toHaveBeenCalled()
  })

  it('付款码异常、仅返回网页或错误时不跳转', async () => {
    for (const patch of [{ qr_image: 'https://bad.invalid/a.png' }, { qr_image: null }, { code: 'PAY-011' }]) {
      store.createRecharge.mockResolvedValue(ok({ ...purchase, ...qr, ...patch }))
      await flow.create(6.5, 'alipay')
      expect(flow.qr.value).toBeNull()
      expect(flow.notice.value.code).toBe(patch.code || 'PAY-010')
      expect(submit).not.toHaveBeenCalled()
    }
  })

  it('手动查询与定时查询互斥，关闭后忽略迟到的反馈', async () => {
    store.createRecharge.mockResolvedValue(ok(qr))
    await flow.create(6.5, 'alipay')
    let release
    store.checkRecharge.mockImplementation(() => new Promise(resolve => { release = resolve }))
    const pending = flow.checkQr(true)
    await vi.advanceTimersByTimeAsync(11000)
    expect(store.checkRecharge).toHaveBeenCalledOnce()
    flow.closeQr()
    release(ok({ ...qr, status: 'SUCCESS' }))
    await pending
    expect(refresh).not.toHaveBeenCalled()
    expect(flow.qr.value).toBeNull()
  })

  it('原码过期停止自动查询，仍能手动确认迟到的到账', async () => {
    store.createRecharge.mockResolvedValue(ok({ ...qr, expires_at: new Date(now + 2000).toISOString() }))
    await flow.create(6.5, 'alipay')
    await vi.advanceTimersByTimeAsync(12000)
    expect(store.checkRecharge).not.toHaveBeenCalled()
    expect(rechargeWindow(flow.qr.value).expired).toBe(true)
    store.checkRecharge.mockResolvedValue(ok({ ...qr, status: 'SUCCESS' }))
    await flow.checkQr(true)
    expect(flow.qr.value).toBeNull()
    expect(refresh).toHaveBeenCalledOnce()
  })
})
