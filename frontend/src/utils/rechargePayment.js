import { ref } from 'vue'
import { getDueCountdownParts, parseDate, serverNow } from './display'

const deadlineFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23',
})

const problems = {
  'PAY-001': '未能确认充值订单是否创建，请先核对充值记录。',
  'PAY-002': '支付地址或表单参数不完整或有误，未提交支付。',
  'PAY-003': '提交支付表单 8 秒后仍停留在钱包页，暂时无法确认是否已打开支付页。',
  'PAY-004': '浏览器提交支付表单时发生错误，无法确认是否已送达支付网关。',
  'PAY-005': '暂时无法确认支付结果，请核对支付平台的扣款记录，稍后再检查。',
  'PAY-006': '本地支付入口已过期，不影响已付款订单到账。',
  'PAY-007': '该支付通道已停用，暂时不能继续支付。',
  'PAY-008': '正在检查或操作过于频繁，请稍后再检查。',
  'PAY-009': '取码失败，请先核对原单，不要重复付款。',
  'PAY-010': '未获得所选渠道的官方付款码，请联系管理员核对。',
  'PAY-011': '支付平台返回的订单信息不一致，请联系管理员核对。',
  'PAY-013': '此页面版本不支持微信扫码，请刷新后再试。',
}

// 只限制本地入口，不用前端时钟把待支付订单改判为失败或关闭。
export function rechargeWindow(item, now = serverNow()) {
  const pending = item.status === 'PENDING'
  const deadline = pending && parseDate(item.expires_at)
  const expired = Boolean(deadline && deadline.getTime() <= now)
  const parts = deadline && getDueCountdownParts(deadline, now)
  const remaining = parts ? [parts.minutes, parts.seconds] : []
  if (parts?.hours) remaining.unshift(parts.hours)
  return {
    canPay: Boolean(pending && item.trade_no && item.can_pay === true && !expired && (deadline || !item.expires_at)),
    expired,
    deadline: deadline ? deadlineFormatter.format(deadline) : '',
    countdown: remaining.map(n => String(n).padStart(2, '0')).join(':'),
  }
}

// 七个业务字段和两项签名字段原样提交。out_trade_no 是本次网关单号，并非本站单号。
const purchaseFields = ['pid', 'type', 'out_trade_no', 'notify_url', 'return_url', 'money', 'name', 'sign', 'sign_type']
function validPurchase({ trade_no, pay_url, params }) {
  if (!trade_no || !params || typeof params !== 'object' || Array.isArray(params)) return false
  if (!purchaseFields.every(key => typeof params[key] === 'string' && params[key].trim())) return false
  try {
    const url = new URL(pay_url)
    const safeScheme = url.protocol === 'https:' || (import.meta.env.DEV && url.origin === window.location?.origin)
    return safeScheme && !url.username && !url.password
  } catch {
    return false
  }
}

// 网关可能整页跳回 /wallet。按当前用户、当前标签页临时记录本次尝试，不存表单或支付地址。
function rememberReturn(userId, { tradeNo, attemptId }) {
  if (userId == null || !attemptId) return
  try {
    sessionStorage.setItem(`wallet:recharge-return:${userId}`, JSON.stringify({ tradeNo, attemptId, at: Date.now() }))
  } catch {
    // 隐私模式禁用存储时仍可用页面内的返回监听和手动查单。
  }
}

function consumeReturn(userId, current) {
  if (userId == null) return
  const key = `wallet:recharge-return:${userId}`
  try {
    const raw = sessionStorage.getItem(key)
    if (!raw) return
    const { tradeNo, attemptId, at } = JSON.parse(raw)
    // 旧页面从 BFCache 返回时不能消费同一标签页中另一笔尝试的标记。
    if (current && (tradeNo !== current.tradeNo || attemptId !== current.attemptId)) return
    sessionStorage.removeItem(key)
    const age = Date.now() - at
    if (age >= 0 && age < 30 * 60_000 && /^[\w-]{1,64}$/.test(tradeNo || '') && /^[0-9a-f]{32}$/.test(attemptId)) {
      return { tradeNo, attemptId }
    }
  } catch {
    // 标记不可读时不从地址栏猜测单号或支付状态。
  }
}

/** 单个钱包页面只允许一次创建、查单或跳转；签名参数仅出现在本次 POST 的表单中。 */
export function createRechargeFlow({ store, userId, onCreated, refresh, onPaid }) {
  const qr = ref(null)
  let poll = null
  function closeQr() {
    clearTimeout(poll)
    qr.value = null
  }

  function finishQr(tradeNo, status) {
    closeQr()
    confirmed.value = { trade_no: tradeNo, status }
    if (status === 'SUCCESS') onPaid?.(tradeNo)
    refresh()
  }

  function openQr(data, order) {
    if (!['wxpay', 'alipay'].includes(order.payment_method)
      || data.status !== 'PENDING' || !data.can_pay || !parseDate(data.expires_at)
      || typeof data.qr_image !== 'string' || !/^data:image\/png;base64,iVBORw0KGgo[A-Za-z0-9+/]+=*$/.test(data.qr_image)) {
      return warn(order.trade_no, 'PAY-010')
    }
    // 只存在本页内存；不进入钱包 store、浏览器缓存或页面地址。
    qr.value = {
      trade_no: order.trade_no, status: 'PENDING', amount: order.amount,
      payable_amount: data.payable_amount ?? order.payable_amount ?? null,
      payment_method: order.payment_method,
      expires_at: data.expires_at, image: data.qr_image, checking: false,
      warning: false, note: '', suspended: false,
    }
    poll = setTimeout(checkQr, 5000)
  }

  async function checkQr(manual = false) {
    const current = qr.value
    if (!current || current.checking || !mounted || hidden || document.hidden) return
    clearTimeout(poll)
    if (!manual && rechargeWindow(current).expired) return
    current.checking = true
    let result
    try {
      result = await store.checkRecharge(current.trade_no)
    } catch {
      // 只重试查询，永不从轮询中创建或续付。
    }
    if (!mounted || qr.value !== current) return
    current.checking = false
    const data = result?.success && result.data?.trade_no === current.trade_no ? result.data : null
    if (['SUCCESS', 'CLOSED', 'FAILED'].includes(data?.status)) {
      finishQr(current.trade_no, data.status)
      return
    }
    const code = data?.code || result?.code
    if (code === 'PAY-007' || code === 'PAY-011' || code === 'PAY-006' || data?.checkout_blocked) {
      closeQr()
      return warn(current.trade_no, code, data?.message)
    }
    current.warning = !data || Boolean(code) || data.status !== 'PENDING'
    current.note = current.warning ? '暂未确认结果，已扣款请勿重复支付。稍后自动再查。'
      : manual ? '暂未确认到账，请勿重复支付。' : ''
    if (!hidden && !document.hidden && !rechargeWindow(current).expired) {
      poll = setTimeout(checkQr, current.warning ? 20000 : 10000)
    }
  }

  const action = ref(null)
  const notice = ref(null)
  const confirmed = ref(null)
  let mounted = false
  let hidden = false
  let generation = 0
  let attempt = null
  let form = null
  let timer = null

  async function report(current, event) {
    if (!current?.tradeNo || !current.attemptId) return
    try {
      await store.reportRechargeEvent(current.tradeNo, event, current.attemptId)
    } catch {
      // 诊断上报不参与支付流程，也不重试或记录签名参数。
    }
  }

  function cleanupForm() {
    clearTimeout(timer)
    timer = null
    form?.remove()
    form = null
    if (action.value?.kind === 'submit') action.value = null
  }

  function warn(tradeNo, code, message, canPay = false) {
    const knownCode = Object.prototype.hasOwnProperty.call(problems, code) ? code : 'PAY-005'
    notice.value = { tradeNo, code: knownCode, text: message || problems[knownCode], canPay }
  }

  function row(item, now) {
    const order = item.status === 'PENDING' && confirmed.value?.trade_no === item.trade_no
      ? { ...item, ...confirmed.value } : item
    const timing = rechargeWindow(order, now)
    const persisted = order.status === 'PENDING' && order.checkout_warning
      ? { code: 'PAY-011', text: order.checkout_warning, canPay: false } : null
    const feedback = notice.value?.tradeNo === order.trade_no ? notice.value : persisted
    const kind = action.value?.tradeNo === order.trade_no ? action.value?.kind : null
    // 查单不确定或服务端不允许续付时，先保留检查入口，不能继续用旧列表的支付资格。
    const canPay = timing.canPay && feedback?.canPay !== false
    const expired = timing.expired || Boolean(timing.deadline && feedback?.code === 'PAY-006')
    const showNotice = !expired || (feedback?.code && !['PAY-002', 'PAY-003', 'PAY-004'].includes(feedback.code))
    const payLabel = kind === 'submit' ? '跳转中…' : kind === 'resume' ? '核对中…' : '立即支付'
    return { ...order, ...timing, expired, canPay, notice: showNotice ? feedback : null, action: kind, payLabel }
  }

  function failPost(code, event) {
    cleanupForm()
    warn(attempt.tradeNo, code, null, true)
    report(attempt, event)
    attempt = null
  }

  function leave() {
    if (hidden) return
    hidden = true
    clearTimeout(poll)
    if (qr.value) qr.value.suspended = true
    generation++
    cleanupForm()
    if (attempt) {
      // 仅表示钱包离开前台，不代表支付页一定打开，更不能当作支付成功。
      rememberReturn(userId, attempt)
      report(attempt, 'PAGEHIDE')
    }
  }

  function enter() {
    if (!hidden || document.hidden) return
    hidden = false
    if (qr.value) {
      qr.value.suspended = false
      qr.value.warning = true
      checkQr()
    }
    if (attempt) {
      consumeReturn(userId, attempt)
      report(attempt, 'RETURN')
      attempt = null
    }
    refresh()
  }

  function visibilityChanged() {
    if (document.hidden) leave()
    else enter()
  }

  function mount(account = userId) {
    if (mounted || account == null) return
    userId = account
    mounted = true
    hidden = false
    document.addEventListener('visibilitychange', visibilityChanged)
    window.addEventListener('pagehide', leave)
    window.addEventListener('pageshow', enter)
    const returned = consumeReturn(userId)
    if (returned) report(returned, 'RETURN')
    return returned?.tradeNo
  }

  function dispose() {
    closeQr()
    mounted = false
    generation++
    document.removeEventListener('visibilitychange', visibilityChanged)
    window.removeEventListener('pagehide', leave)
    window.removeEventListener('pageshow', enter)
    cleanupForm()
    attempt = null
    confirmed.value = null
    notice.value = null
    action.value = null
  }

  function onTimeout() {
    if (!attempt || hidden) return
    if (document.hidden) leave()
    else failPost('PAY-003', 'TIMEOUT')
  }

  function post(data) {
    attempt = { tradeNo: data.trade_no, attemptId: data.attempt_id }
    if (!validPurchase(data)) return failPost('PAY-002', 'INVALID_PARAMS')
    action.value = { kind: 'submit', tradeNo: data.trade_no }
    try {
      form = document.createElement('form')
      form.method = 'POST'
      form.action = data.pay_url
      form.target = '_self'
      form.hidden = true
      for (const [name, value] of Object.entries(data.params)) {
        const field = document.createElement('input')
        field.type = 'hidden'
        field.name = name
        field.value = value
        form.appendChild(field)
      }
      document.body.appendChild(form)
      form.submit()
    } catch {
      return failPost('PAY-004', 'SUBMIT_ERROR')
    }
    report(attempt, 'SUBMIT')
    // 不在 submit 后同步移除表单；等页面离开、超时或视图卸载再清理。
    if (attempt && !hidden) timer = setTimeout(onTimeout, 8000)
  }

  function begin(kind, tradeNo) {
    if (action.value || qr.value || !mounted || hidden || document.hidden) return false
    action.value = { kind, tradeNo }
    notice.value = null
    return true
  }

  async function create(amount, method) {
    if (!begin('create')) return
    const version = generation
    const request = action.value
    let result
    try {
      result = await store.createRecharge(amount, method)
    } catch {
      // 网络中断不等于建单失败，更不能自动重试建单。
    }
    if (!mounted || request !== action.value) return
    action.value = null
    if (!result?.success) {
      const code = problems[result?.code] ? result.code : 'PAY-001'
      return `${code} · ${result?.error || problems[code]}`
    }
    const data = result.data || {}
    if (!data.trade_no) {
      onCreated(null)
      return warn(null, 'PAY-002', '未收到充值订单号，请先核对充值记录，不要重复付款。')
    }
    const order = {
      trade_no: data.trade_no, amount: data.amount ?? amount,
      payable_amount: data.payable_amount ?? null, payment_method: method,
      status: data.status || 'PENDING', expires_at: data.expires_at, can_pay: data.can_pay !== false,
      ...(data.checkout_mode === 'QR' ? { checkout_mode: 'QR' } : {}),
    }
    onCreated(order)
    // 建单请求期间切到后台也要能找到新单，但不能在返回时突然拉起支付。
    if (generation !== version || document.hidden) return
    if (['SUCCESS', 'FAILED', 'CLOSED'].includes(data.status)) return finishQr(order.trade_no, data.status)
    if (data.code) return warn(order.trade_no, data.code, data.message, data.can_pay === true)
    if (rechargeWindow(order).expired) return warn(order.trade_no, 'PAY-006')
    if (data.checkout_mode === 'QR') return openQr(data, order)
    post(data)
  }

  async function query(order, resume = false) {
    const tradeNo = order.trade_no
    const current = row(order)
    if (!tradeNo || current.status !== 'PENDING' || (resume && !current.canPay)) return
    if (!begin(resume ? 'resume' : 'check', tradeNo)) return
    const version = generation
    const request = action.value
    let result
    try {
      // resume 自带服务端查单，不串行调用 check，避免重复查询与限频。
      result = resume ? await store.resumeRecharge(tradeNo) : await store.checkRecharge(tradeNo)
    } catch {
      // 按查单结果未知处理，绝不据此再次提交。
    }
    if (!mounted || request !== action.value) return
    action.value = null
    if (generation !== version || document.hidden) return
    const data = result?.data
    if (!result?.success) return warn(tradeNo, result?.code, result?.code === 'PAY-008' && result.error)
    if (data?.trade_no !== tradeNo) return warn(tradeNo, 'PAY-005')
    if (['SUCCESS', 'FAILED', 'CLOSED'].includes(data.status)) {
      confirmed.value = { trade_no: tradeNo, status: data.status }
      refresh()
      return
    }
    if (data.status !== 'PENDING') return warn(tradeNo, 'PAY-005')
    if (data.code) return warn(tradeNo, data.code, data.message, ['PAY-008', 'PAY-009'].includes(data.code) && data.can_pay === true)
    const timing = rechargeWindow(data)
    if (timing.expired || rechargeWindow(order).expired) return warn(tradeNo, 'PAY-006')
    if (resume && timing.canPay && (data.checkout_mode === 'QR' || order.checkout_mode === 'QR')) {
      return openQr(data, order)
    }
    if (resume && timing.canPay) return post(data)
    if (resume) return warn(tradeNo, 'PAY-005', data.message)
    notice.value = { tradeNo, text: data.message || '暂未查到付款成功记录。', canPay: timing.canPay }
  }

  // 列表先于查单或计时器确认终态时，不能再跳转或显示超时提示。
  function reconcile(items) {
    const settled = tradeNo => items.some(item => item.trade_no === tradeNo && item.status !== 'PENDING')
    if (qr.value && settled(qr.value.trade_no)) {
      const done = items.find(item => item.trade_no === qr.value.trade_no)
      finishQr(done.trade_no, done.status)
    }
    if (action.value?.tradeNo && settled(action.value.tradeNo)) {
      generation++
      cleanupForm()
      attempt = null
    }
    if (notice.value && settled(notice.value.tradeNo)) notice.value = null
    if (confirmed.value && settled(confirmed.value.trade_no)) confirmed.value = null
  }

  return { action, notice, row, mount, dispose, create, query, reconcile, qr, checkQr, closeQr }
}
