<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import PaymentPasswordModal from '@/components/PaymentPasswordModal.vue'
import PaymentCheckout from '@/components/PaymentCheckout.vue'
import api from '@/utils/api'
import { canWithdraw, paymentInputError, paymentMode } from '@/utils/paymentPassword'
import { createRechargeFlow } from '@/utils/rechargePayment'
import { wechatErrorText } from '@/utils/wechat'
import { useAuthStore } from '@/stores/auth'
import { useAfterSalesStore } from '@/stores/afterSales'
import { useOrdersStore } from '@/stores/orders'
import { useWalletStore } from '@/stores/wallet'
import { useWithdrawalSettingsStore } from '@/stores/withdrawalSettings'
import {
  TRANSACTION_TYPE_META,
  WITHDRAWAL_CHANNELS,
  getChannelLabel,
  getRechargeStatusMeta,
  getTransactionTypeLabel,
  getWithdrawalStatusLabel,
  getWithdrawalStatusTagClass,
} from '@/stores/wallet'
import { getClaimSettlementMeta } from '@/utils/order'
import { formatCount, formatDateTime, formatOrderPrice, formatPrice, serverNow } from '@/utils/display'
import { quotaNotice, validateWithdrawAmount } from '@/utils/withdrawRules'

const route = useRoute()
const router = useRouter()
const walletStore = useWalletStore()
const authStore = useAuthStore()
const ordersStore = useOrdersStore()
const afterSalesStore = useAfterSalesStore()
const withdrawalSettings = useWithdrawalSettingsStore()

const showWithdrawalModal = ref(false)
const withdrawalBanNotice = ref('')
const withdrawModalTrigger = ref(null)
const withdrawAmountInput = ref(null)
let previousBodyOverflow = ''

// 到账倒计时按秒跳动：now 用服务器校准时间（设备本地时钟可能偏差数秒）
const now = ref(serverNow())
let countdownTimer = null

// 交付后的订单按审核与自动结算拆分，避免把已审核记录继续显示为待审核。
const reviewClaims = computed(() => ordersStore.myClaims)
const pendingReviewClaims = computed(() => reviewClaims.value.filter((claim) => getClaimSettlementMeta(claim, now.value).isPendingReview))
const pendingSettlementClaims = computed(() => reviewClaims.value.filter((claim) => getClaimSettlementMeta(claim, now.value).isPendingSettlement))
const reviewLoading = computed(() => ordersStore.myClaimsLoading)
const reviewPagination = computed(() => ordersStore.myClaimsPagination)

async function fetchReviewClaims(page = 1) {
  // 「交易中订单」= 进行中（CLAIMED）+ 待审核/待结算（DELIVERED）：
  // 只拉 DELIVERED 会漏掉正在做的单（2026-12-18 老板反馈）。
  // ACTIVE 是后端支持的聚合筛选值，管理员账号同样能看自己的接单记录。
  await ordersStore.fetchMyClaims('ACTIVE', page, 20)
}

function handleReviewPage(page) {
  if (page < 1 || page > reviewPagination.value.pages || page === reviewPagination.value.page) return
  fetchReviewClaims(page)
}

// ── 易支付充值 ──
const rechargeConfig = computed(() => walletStore.rechargeConfig)
const rechargeForm = ref({ amount: '', paymentMethod: '' })
const rechargeError = ref('')
const rechargeMessage = ref({ type: '', text: '' })
const showRechargeModal = ref(false)
const paidTrade = ref('')
const inlineCheckout = computed(() => {
  const method = rechargeForm.value.paymentMethod
  return ['alipay', 'wxpay'].includes(method) && rechargeConfig.value[`${method}_mode`] === 'QR'
})
const rechargeList = ref(null)
const newRecharge = ref(null)
const copyResult = ref(null)
const rechargeFlow = createRechargeFlow({
  store: walletStore,
  userId: authStore.user?.id,
  onCreated(order) {
    // 首屏列表慢或暂不可用时仍展示本次订单；只保留展示字段，不保留表单内容。
    newRecharge.value = order
    rechargeForm.value.amount = ''
    showRechargeRecords()
    refreshRecharge(1)
  },
  refresh: refreshRecharge,
  onPaid(tradeNo) { paidTrade.value = tradeNo },
})
const { action: rechargeAction, notice: rechargeNotice, qr: qrCheckout } = rechargeFlow
const submittingRecharge = computed(() => Boolean(rechargeAction.value))

function openRecharge() {
  if (submittingRecharge.value) return
  rechargeError.value = ''
  rechargeMessage.value = { type: '', text: '' }
  paidTrade.value = ''
  showRechargeModal.value = true
}

function closeRecharge() {
  if (submittingRecharge.value) return
  showRechargeModal.value = false
}

// 充值记录状态标签统一走 store 的 RECHARGE_STATUS_META（含 FAILED），
// 避免用户端与后台「支付记录」两处文案各写一份、改一处漏一处。
function getRechargeMethodLabel(type) {
  return rechargeConfig.value.pay_methods.find((item) => item.type === type)?.name || ({ alipay: '支付宝', wxpay: '微信' })[type] || type || '-'
}

// 充值方式配置到位后默认选中第一项（避免按钮组空选）
watch(
  rechargeConfig,
  (config) => {
    const methods = config?.pay_methods || []
    if (methods.length && !methods.some((item) => item.type === rechargeForm.value.paymentMethod)) {
      rechargeForm.value.paymentMethod = methods[0].type
    }
  },
  { immediate: true }
)

function showRechargeRecords() {
  showRechargeModal.value = false
  walletPanelTab.value = 'recharges'
  activeHistoryFilter.value = 'recharges'
  historyLoaded.value.recharges = false
  nextTick(() => {
    rechargeList.value?.focus({ preventScroll: true })
    rechargeList.value?.scrollIntoView({ block: 'start' })
  })
}

function refreshRecharge(page) {
  now.value = serverNow()
  walletStore.fetchWallet()
  if (walletPanelTab.value === 'recharges' || historyLoaded.value.recharges) {
    loadHistory('recharges', page || myRechargesPagination.value.page || 1, true)
  }
  if (walletPanelTab.value === 'transactions') loadHistory('transactions', 1, true)
  else historyLoaded.value.transactions = false
}

async function copyTradeNo(tradeNo) {
  let copied = false
  try {
    await navigator.clipboard.writeText(tradeNo)
    copied = true
  } catch {
    // 部分内置浏览器不提供 Clipboard API，失败时保留可选中的完整订单号。
    const field = document.createElement('textarea')
    field.value = tradeNo
    field.readOnly = true
    field.className = 'sr-only'
    document.body.appendChild(field)
    try {
      field.select()
      copied = document.execCommand('copy')
    } catch {
      copied = false
    } finally {
      field.remove()
    }
  }
  copyResult.value = { tradeNo, copied }
}

function validateRechargeForm() {
  const amount = Number(rechargeForm.value.amount)
  const min = Number(rechargeConfig.value.min_amount)
  const minText = rechargeConfig.value.min_amount || '1.00'

  if (rechargeForm.value.amount === '' || !Number.isFinite(amount) || amount < min) {
    rechargeError.value = `充值金额不能低于 ${minText} 元`
    return false
  }
  if (!rechargeForm.value.paymentMethod) {
    rechargeError.value = '请选择支付方式'
    return false
  }
  rechargeError.value = ''
  return true
}

async function submitRecharge() {
  if (submittingRecharge.value || walletStore.submitting) return
  rechargeMessage.value = { type: '', text: '' }
  if (!validateRechargeForm()) return
  const error = await rechargeFlow.create(Number(rechargeForm.value.amount), rechargeForm.value.paymentMethod)
  if (error) rechargeMessage.value = { type: 'error', text: error }
}

function handleRechargesPage(page) {
  if (submittingRecharge.value || walletStore.myRechargesLoading) return
  if (page < 1 || page > myRechargesPagination.value.pages || page === myRechargesPagination.value.page) {
    return
  }
  loadHistory('recharges', page, true)
}

async function fetchRechargeData() {
  // 管理员同样可以充值（便于联调），因此不做角色区分
  await walletStore.fetchRechargeConfig()
}

// ── 保证金：可用余额转入保证金，按门槛匹配阶梯权益 ──
const depositOverview = computed(() => walletStore.depositOverview)
const depositForm = ref({ amount: '' })
const depositError = ref('')
const depositMessage = ref({ type: '', text: '' })
const submittingDeposit = ref(false)

// 保证金管理弹层（2026-12-18 老板要求）：顶部一行摘要卡，转入/转回放进弹层，
// 卡片高度从原来的长表单压到约 1/4，也不再占页面底部。
const showDepositModal = ref(false)
const depositModalTrigger = ref(null)
const depositModalBusy = computed(
  () =>
    submittingDeposit.value
    || submittingDepositReturn.value
    || Boolean(walletStore.depositSubmitting),
)

function openDepositModal() {
  depositError.value = ''
  depositReturnError.value = ''
  depositMessage.value = { type: '', text: '' }
  showDepositModal.value = true
}

function closeDepositModal() {
  if (depositModalBusy.value) return
  showDepositModal.value = false
  nextTick(() => depositModalTrigger.value?.focus())
}

// 保证金模式未开启但有余额时也要展示卡片，保证用户能把钱转回去
const showDepositCard = computed(
  () => Boolean(depositOverview.value?.enabled) || Number(depositOverview.value?.deposit_balance || 0) > 0
)

const depositWaitText = computed(() => {
  const seconds = depositOverview.value?.wait_seconds
  if (seconds == null) return '—'
  return Number(seconds) === 0 ? '立即可接' : `${seconds} 秒`
})

const depositSettleText = computed(() => {
  const raw = depositOverview.value?.settle_hours
  // 留空（null）= 该档不承诺时长，按订单到账时效；不能当 0 显成「立即结算」
  if (raw == null || raw === '') return '按订单时效'
  const hours = Number(raw)
  if (!Number.isFinite(hours) || hours < 0) return '—'
  if (hours === 0) return '立即结算'
  if (hours < 24) return `${hours} 小时`
  if (hours % 24 === 0) return `${hours / 24} 天`
  return `${hours} 小时`
})

const depositTierText = computed(() => {
  const threshold = depositOverview.value?.current_threshold
  return threshold == null ? '—' : `≥ ${formatPrice(threshold)}`
})

async function submitDepositTransfer() {
  depositMessage.value = { type: '', text: '' }
  const amount = Number(depositForm.value.amount)
  if (!depositForm.value.amount || !Number.isFinite(amount) || amount <= 0) {
    depositError.value = '请输入要转入的保证金金额'
    return
  }
  if (depositOverview.value && amount > Number(depositOverview.value.available_balance)) {
    depositError.value = '转入金额不能超过可用余额'
    return
  }
  depositError.value = ''
  submittingDeposit.value = true
  const result = await walletStore.transferToDeposit(amount)
  submittingDeposit.value = false
  if (!result.success) {
    depositMessage.value = { type: 'error', text: result.error || '转入保证金失败' }
    return
  }
  depositMessage.value = { type: 'success', text: '保证金已转入并冻结' }
  depositForm.value.amount = ''
  await Promise.all([walletStore.fetchDepositOverview(), walletStore.fetchWallet()])
}

async function fetchDepositData() {
  // 管理员同样查看自己的保证金（老板账号是 ADMIN 且实际有保证金余额）
  await walletStore.fetchDepositOverview()
}

const depositReturnForm = ref({ amount: '' })
const depositReturnError = ref('')
const submittingDepositReturn = ref(false)

const hasDepositBalance = computed(() => Number(depositOverview.value?.deposit_balance || 0) > 0)

async function submitDepositReturn() {
  depositMessage.value = { type: '', text: '' }
  const amount = Number(depositReturnForm.value.amount)
  if (!depositReturnForm.value.amount || !Number.isFinite(amount) || amount <= 0) {
    depositReturnError.value = '请输入要转回的保证金金额'
    return
  }
  if (amount > Number(depositOverview.value?.deposit_balance || 0)) {
    depositReturnError.value = '转回金额不能超过保证金余额'
    return
  }
  if (!depositOverview.value?.can_return) {
    depositReturnError.value = depositOverview.value?.return_block_reason || '当前不能转回余额'
    return
  }
  depositReturnError.value = ''
  submittingDepositReturn.value = true
  const result = await walletStore.transferFromDeposit(amount)
  submittingDepositReturn.value = false
  if (!result.success) {
    depositReturnError.value = result.error || '转回余额失败'
    return
  }
  depositMessage.value = { type: 'success', text: '保证金已转回可用余额' }
  depositReturnForm.value.amount = ''
  await Promise.all([walletStore.fetchDepositOverview(), walletStore.fetchWallet()])
}

const withdrawForm = ref({ amount: '', channel: 'ALIPAY', account_name: '', account_no: '' })
const formErrors = ref({})
const withdrawMessage = ref({ type: '', text: '' })
const submittingWithdrawal = ref(false)

// 用户端只开放支付宝 / 微信；银行卡渠道已下线，仅历史提现记录仍用 BANK 标签展示
const USER_WITHDRAWAL_CHANNELS = WITHDRAWAL_CHANNELS.filter((channel) => channel.value !== 'BANK')

// 渠道开关：后台关闭的渠道在表单里禁用并标注，提交时服务端还会再拦一次
const channelOptions = computed(() =>
  USER_WITHDRAWAL_CHANNELS.map((channel) => {
    const enabled = withdrawalSettings.isChannelEnabled(channel.value)
    return {
      value: channel.value,
      label: enabled ? channel.label : `${channel.label}（暂未开放）`,
      enabled,
    }
  })
)

// 历史状态 / 缓存的表单值若指向已下线的 BANK，回退到支付宝
watch(
  channelOptions,
  (options) => {
    if (!options.some((item) => item.value === withdrawForm.value.channel)) {
      withdrawForm.value.channel = options[0]?.value || 'ALIPAY'
    }
  },
  { immediate: true }
)

// 当前选中的渠道被后台关掉时（设置变更 / 缓存过期）在表单内提示更换
const currentChannelDisabled = computed(() => {
  const option = channelOptions.value.find((item) => item.value === withdrawForm.value.channel)
  return option ? !option.enabled : false
})

// ── 收款二维码（ALIPAY / WECHAT 可选，PNG/JPEG/WebP ≤10MB）──
const qrcode = ref(null) // 上传成功后 {url,name,size,content_type}
const qrcodeUploading = ref(false)
const qrcodeError = ref('')
const QRCODE_TYPES = ['image/png', 'image/jpeg', 'image/webp']
const QRCODE_MAX_SIZE = 10 * 1024 * 1024

// 仅支付宝 / 微信渠道显示上传控件；切换渠道保留已传二维码，仅按渠道显隐
const showQrcodeUpload = computed(() => ['ALIPAY', 'WECHAT'].includes(withdrawForm.value.channel))
const withdrawalModalBusy = computed(() => submittingWithdrawal.value || qrcodeUploading.value || walletStore.submitting)

// 密码和微信授权状态只在当前页面使用，离开钱包后不保留。
const paymentStatus = ref(null)
const paymentReady = ref(false)
const paymentLoading = ref(false)
const paymentModal = ref(null)
const withdrawalPin = ref('')
const paymentAction = computed(() => {
  if (!paymentReady.value) return '加载中…'
  if (!paymentStatus.value) return '重新加载'
  if (!paymentStatus.value.enabled) return '维护中'
  if (paymentStatus.value.state === 'unset') return '去设置'
  if (paymentStatus.value.state === 'reset_required') return '重新设置'
  return '管理'
})
let requestId = 0

async function refreshPayment() {
  const id = ++requestId
  paymentLoading.value = true
  let status = null
  try {
    const { data } = await api.get('/wallet/payment-password', { withCredentials: true })
    if (paymentMode(data) !== 'error') status = data
  } catch {
    // 配置加载失败时保留余额、历史记录等其他区域，仅暂停提现入口。
  }
  if (id !== requestId) return
  paymentStatus.value = status
  paymentLoading.value = false
  paymentReady.value = true
  if (showWithdrawalModal.value && !canWithdraw(status) && !submittingWithdrawal.value) {
    showWithdrawalModal.value = false
    await nextTick()
    if (status?.withdrawal_ban_reason) withdrawalBanNotice.value = status.withdrawal_ban_reason
    else paymentModal.value = { continueWithdrawal: true }
  }
}

function syncCountdown() {
  window.clearInterval(countdownTimer)
  if (document.hidden) return
  now.value = serverNow()
  countdownTimer = window.setInterval(() => { now.value = serverNow() }, 1000)
}

function refreshVisiblePayment() {
  syncCountdown()
  if (!document.hidden && !paymentLoading.value && !submittingWithdrawal.value) refreshPayment()
}

async function managePayment() {
  if (paymentLoading.value || withdrawalModalBusy.value) return
  const fromWithdrawal = showWithdrawalModal.value
  if (fromWithdrawal) {
    showWithdrawalModal.value = false
    await nextTick()
  }
  await refreshPayment()
  paymentModal.value = { continueWithdrawal: fromWithdrawal }
}

async function paymentSaved(message) {
  const resume = paymentModal.value?.continueWithdrawal
  paymentModal.value = null
  if (resume) {
    await openWithdrawal()
  } else {
    withdrawMessage.value = { type: 'success', text: message }
    await refreshPayment()
  }
}

async function startPayment() {
  const verified = route.query.payment_wechat === 'verified'
  const issue = route.query.wechat_error
  if (verified || issue) {
    const query = { ...route.query }
    delete query.payment_wechat
    delete query.wechat_error
    router.replace({ query })
  }
  await refreshPayment()
  if (verified || issue) {
    // 回调参数只用于提示。只有服务端确认原绑定微信后才展示修改表单。
    const error = issue ? wechatErrorText(issue)
      : paymentMode(paymentStatus.value) === 'authorize' ? '微信确认已过期，请重新扫码。' : ''
    paymentModal.value = { initialError: error }
  }
}

async function openWithdrawal() {
  if (paymentLoading.value || withdrawalModalBusy.value) return
  await refreshPayment()
  if (paymentStatus.value?.withdrawal_ban_reason) {
    withdrawalBanNotice.value = paymentStatus.value.withdrawal_ban_reason
    return
  }
  if (!canWithdraw(paymentStatus.value)) {
    paymentModal.value = { continueWithdrawal: true }
    return
  }
  formErrors.value = {}
  qrcodeError.value = ''
  withdrawMessage.value = { type: '', text: '' }
  showWithdrawalModal.value = true
}

function closeWithdrawal() {
  if (withdrawalModalBusy.value) return
  showWithdrawalModal.value = false
  nextTick(() => withdrawModalTrigger.value?.focus())
}

watch(showWithdrawalModal, async (isOpen) => {
  if (!isOpen) {
    withdrawalPin.value = ''
    document.body.style.overflow = previousBodyOverflow
    return
  }
  previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  await nextTick()
  withdrawAmountInput.value?.focus()
})

async function handleQrcodeChange(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  qrcodeError.value = ''
  if (!QRCODE_TYPES.includes((file.type || '').toLowerCase())) {
    qrcodeError.value = '二维码仅支持 PNG、JPEG、WebP 图片'
    return
  }
  if (file.size > QRCODE_MAX_SIZE) {
    qrcodeError.value = '二维码图片不能超过 10MB'
    return
  }
  qrcodeUploading.value = true
  const result = await walletStore.uploadWithdrawalQrcode(file)
  qrcodeUploading.value = false
  if (result.success) {
    qrcode.value = result.data
  } else {
    qrcodeError.value = result.error || '二维码上传失败'
  }
}

function removeQrcode() {
  qrcode.value = null
  qrcodeError.value = ''
}

const walletInfo = computed(() =>
  walletStore.wallet || { available_balance: 0, frozen_balance: 0, total_income: 0, total_withdrawn: 0 }
)

// 提现机会提示：now 每秒推进，跨过刷新点（如下午 12:00 / 间隔到期）时自动解除禁用
const withdrawQuotaNotice = computed(() => quotaNotice(walletStore.quota, now.value))

// 提现手续费：后台按百分比配置，申请时从提现金额中扣除，实际到账 = 申请金额 - 手续费。
const withdrawalFeeRate = computed(() => {
  const rate = Number(walletStore.quota?.withdrawal_fee_rate ?? 0)
  return Number.isFinite(rate) && rate > 0 ? rate : 0
})
const withdrawalAmountValue = computed(() => {
  const value = Number(withdrawForm.value.amount)
  return Number.isFinite(value) && value > 0 ? value : 0
})
const withdrawalFeeAmount = computed(() => {
  if (!withdrawalFeeRate.value || !withdrawalAmountValue.value) return 0
  // 费率是百分数：100 × 5% = 5.00；四舍五入到分
  return Math.round(withdrawalAmountValue.value * withdrawalFeeRate.value) / 100
})
const withdrawalNetAmount = computed(() =>
  Math.max(withdrawalAmountValue.value - withdrawalFeeAmount.value, 0)
)

// 售后进行中冻结提现：打手有 PENDING 售后时禁用提交。
// 双保险：列表拉到的进行中售后 + 提交时后端返回同样文案（列表竞态未刷新到）。
const afterSaleBlockedByServer = ref(false)
const afterSaleWithdrawBlocked = computed(() =>
  !authStore.isAdmin
  && (afterSalesStore.hasPendingBoosterAfterSale || afterSaleBlockedByServer.value)
)

async function fetchAfterSaleGuard() {
  // 管理员无打手提现场景，/after-sales/mine 对管理员无意义，跳过
  if (authStore.isAdmin) return
  await afterSalesStore.fetchMyAfterSales({ role: 'booster', status: 'pending' })
}

// 售后进行中冻结提现：提示条按钮直达自己的「我的订单 → 接单状态：售后中」列表。
// 与 store 的 hasPendingBoosterAfterSale 同判据：PENDING 即进行中。
const pendingAfterSale = computed(() => (
  afterSalesStore.myAfterSales.find((item) => item?.status === 'PENDING') || null
))

function openAfterSaleOrders() {
  router.push({ name: 'orders', query: { tab: 'claims', claim_status: 'AFTER_SALE' } })
}

// 统计卡＝白卡同款，仅数字颜色区分语义（文档 5 节：可用余额/提现=ink-1、冻结=warning、收入=success）

const transactions = computed(() => walletStore.transactions)
const transactionsPagination = computed(() => walletStore.transactionsPagination)
const myWithdrawals = computed(() => walletStore.myWithdrawals)
const myWithdrawalsPagination = computed(() => walletStore.myWithdrawalsPagination)
const activeHistoryFilter = ref('transactions')
const historyLoaded = ref({ transactions: false, recharges: false, withdrawals: false })
const myRechargesPagination = computed(() => historyLoaded.value.recharges
  ? walletStore.myRechargesPagination
  : { page: 1, pages: 1 })
const myRecharges = computed(() => {
  const items = historyLoaded.value.recharges ? walletStore.myRecharges : []
  const preview = newRecharge.value
  const rows = preview && !items.some(item => item.trade_no === preview.trade_no) ? [preview, ...items] : items
  return rows.map(item => rechargeFlow.row(item, now.value))
})

const showRechargeIssue = ref(false)
const issueOrder = computed(() => myRecharges.value.find(item => item.trade_no === rechargeNotice.value?.tradeNo))
const issueDialog = ref(null)
watch(rechargeNotice, notice => {
  showRechargeIssue.value = Boolean(notice?.code && notice.tradeNo)
})
watch(showRechargeIssue, (open, _, onCleanup) => {
  if (!open) return
  const overflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  nextTick(() => issueDialog.value?.focus())
  onCleanup(() => {
    document.body.style.overflow = overflow
    rechargeList.value?.focus({ preventScroll: true })
  })
})

watch(() => walletStore.myRecharges, items => {
  rechargeFlow.reconcile(items)
  if (newRecharge.value && items.some(item => item.trade_no === newRecharge.value.trade_no)) newRecharge.value = null
})
const historyError = ref('')
const WALLET_HISTORY_PAGE_SIZE = 6
const historyFilterOptions = [
  { id: 'transactions', label: '资金流水' },
  { id: 'recharges', label: '充值记录' },
  { id: 'withdrawals', label: '提现记录' },
]
const activeHistoryLabel = computed(() =>
  historyFilterOptions.find((item) => item.id === activeHistoryFilter.value)?.label || '资金流水'
)
const historyPagination = computed(() => {
  if (activeHistoryFilter.value === 'recharges') return myRechargesPagination.value
  if (activeHistoryFilter.value === 'withdrawals') return myWithdrawalsPagination.value
  return transactionsPagination.value
})
const historyLoading = computed(() => {
  if (activeHistoryFilter.value === 'recharges') return walletStore.myRechargesLoading
  if (activeHistoryFilter.value === 'withdrawals') return walletStore.myWithdrawalsLoading
  return walletStore.transactionsLoading
})
const historyRequestIds = { transactions: 0, recharges: 0, withdrawals: 0 }

async function loadHistory(filter = activeHistoryFilter.value, page = 1, force = false) {
  if (activeHistoryFilter.value === filter) historyError.value = ''
  if (!force && page === 1 && historyLoaded.value[filter]) return
  const requestId = ++historyRequestIds[filter]

  const options = { page, pageSize: WALLET_HISTORY_PAGE_SIZE }
  let result
  if (filter === 'recharges') result = await walletStore.fetchMyRecharges(options)
  else if (filter === 'withdrawals') result = await walletStore.fetchMyWithdrawals(options)
  else result = await walletStore.fetchTransactions(options)

  if (result?.stale || requestId !== historyRequestIds[filter]) return result
  if (result?.success) {
    historyLoaded.value = { ...historyLoaded.value, [filter]: true }
    if (filter === 'recharges' && page !== 1) newRecharge.value = null
  } else if (activeHistoryFilter.value === filter) {
    historyError.value = result?.error || '记录加载失败，请重试'
  }
  return result
}

// 账户与订单合并卡（2026-12-18 老板要求）：卡内顶部四页签。
// 管理员不接单，看不到「交易中订单」，其余三档照常。
const WALLET_PANEL_TAB_DEFS = [
  { id: 'claims', label: '交易中订单' },
  { id: 'transactions', label: '资金流水' },
  { id: 'recharges', label: '充值记录' },
  { id: 'withdrawals', label: '提现记录' },
]
const walletPanelTabs = computed(() => WALLET_PANEL_TAB_DEFS)
const walletPanelTab = ref('claims')
const walletPanelLoading = computed(() =>
  walletPanelTab.value === 'claims' ? reviewLoading.value : historyLoading.value,
)

function switchWalletPanel(tabId) {
  if (tabId === walletPanelTab.value) return
  walletPanelTab.value = tabId
  if (tabId === 'claims') {
    fetchReviewClaims(1)
    return
  }
  activeHistoryFilter.value = tabId
  loadHistory(tabId, 1)
}

function refreshWalletPanel() {
  if (walletPanelTab.value === 'claims') {
    fetchReviewClaims(reviewPagination.value.page || 1)
    return
  }
  refreshWalletHistory()
}


function refreshWalletHistory() {
  return loadHistory(activeHistoryFilter.value, historyPagination.value.page, true)
}

function messageClass(type) {
  if (type === 'success') return 'message-success'
  if (type === 'error') return 'message-error'
  return 'message-info'
}

function transactionDirection(item) {
  const meta = TRANSACTION_TYPE_META[item.type]
  const amount = Number(item.amount ?? 0)
  if (!meta || meta.direction === 'auto') {
    return amount >= 0 ? 'in' : 'out'
  }
  return meta.direction
}

function transactionAmountText(item) {
  const amount = Math.abs(Number(item.amount ?? 0))
  return `${transactionDirection(item) === 'in' ? '+' : '-'}${formatPrice(amount)}`
}

function transactionAmountClass(item) {
  return transactionDirection(item) === 'in' ? 'text-success' : 'text-danger'
}

function validateWithdrawForm() {
  const errors = {}

  const amountError = validateWithdrawAmount(withdrawForm.value.amount, walletInfo.value.available_balance)
  if (amountError) {
    errors.amount = amountError
  }

  if (!withdrawForm.value.account_name.trim()) {
    errors.account_name = '请填写收款人姓名'
  }

  if (!withdrawForm.value.account_no.trim()) {
    errors.account_no = '请填写收款账号'
  }

  const passwordError = paymentInputError(withdrawalPin.value)
  if (passwordError) errors.payment_password = passwordError
  formErrors.value = errors
  return Object.keys(errors).length === 0
}

async function submitWithdrawal() {
  if (withdrawalModalBusy.value || !canWithdraw(paymentStatus.value)) return
  withdrawMessage.value = { type: '', text: '' }
  if (!validateWithdrawForm()) {
    return
  }

  submittingWithdrawal.value = true
  const payload = {
    amount: Number(withdrawForm.value.amount),
    channel: withdrawForm.value.channel,
    account_name: withdrawForm.value.account_name.trim(),
    account_no: withdrawForm.value.account_no.trim(),
    payment_password: withdrawalPin.value,
  }
  if (qrcode.value?.url) {
    payload.qrcode_url = qrcode.value.url
  }
  withdrawalPin.value = ''
  const result = await walletStore.createWithdrawal(payload)

  if (result.success) {
    const feeText = withdrawalFeeAmount.value > 0
      ? `，扣除手续费 ${formatPrice(withdrawalFeeAmount.value)} 后预计到账 ${formatPrice(withdrawalNetAmount.value)}`
      : ''
    withdrawMessage.value = {
      type: 'success',
      text: `提现申请已提交${feeText}，请等待管理员审核打款`,
    }
    withdrawForm.value = {
      amount: '',
      channel: withdrawForm.value.channel,
      account_name: withdrawForm.value.account_name,
      account_no: withdrawForm.value.account_no,
    }
    formErrors.value = {}
    removeQrcode()
    const historyRefreshes = []
    if (historyLoaded.value.transactions) historyRefreshes.push(loadHistory('transactions', 1, true))
    if (historyLoaded.value.withdrawals) historyRefreshes.push(loadHistory('withdrawals', 1, true))
    await Promise.all([refreshAll(), ...historyRefreshes])
    submittingWithdrawal.value = false
    showWithdrawalModal.value = false
  } else {
    withdrawMessage.value = { type: 'error', text: result.error || '提交失败' }
    // 后端也以售后文案拒绝时（进行中售后列表还没刷新到的竞态），就地抬起冻结提示
    if (/售后/.test(result.error || '')) {
      afterSaleBlockedByServer.value = true
    }
  }
  submittingWithdrawal.value = false
  if (!result.success) await refreshPayment()
}

function handleTransactionsPage(page) {
  if (page < 1 || page > transactionsPagination.value.pages || page === transactionsPagination.value.page) {
    return
  }
  loadHistory('transactions', page, true)
}

function handleWithdrawalsPage(page) {
  if (page < 1 || page > myWithdrawalsPagination.value.pages || page === myWithdrawalsPagination.value.page) {
    return
  }
  loadHistory('withdrawals', page, true)
}

async function refreshAll() {
  await Promise.all([
    walletStore.fetchWallet(),
    walletStore.fetchQuota(),
  ])
}

function mountCheckout(userId) {
  // 整页回跳时 /auth/me 可能晚于钱包挂载，必须等真实身份到位再消费标记。
  const returnedTradeNo = rechargeFlow.mount(userId)
  if (returnedTradeNo && walletPanelTab.value !== 'recharges') {
    showRechargeRecords()
    loadHistory('recharges', 1, true)
  }
  return returnedTradeNo
}

watch(() => authStore.user?.id, id => {
  if (id != null) mountCheckout(id)
})

onMounted(() => {
  startPayment()
  document.addEventListener('visibilitychange', refreshVisiblePayment)
  window.addEventListener('payment-policy-changed', refreshPayment)
  const returnedTradeNo = mountCheckout(authStore.user?.id)
  if (route.query.recharge_return === '1') {
    // 部分内置浏览器跨页不保留 sessionStorage。地址只用于定位，支付结果只读接口。
    if (!returnedTradeNo) {
      showRechargeRecords()
      loadHistory('recharges', 1, true)
    }
    router.replace({ query: { ...route.query, recharge_return: undefined, recharge: undefined } })
  } else if (route.query.recharge === '1' && !authStore.isAdmin) {
    if (!returnedTradeNo) openRecharge()
    router.replace({ query: { ...route.query, recharge: undefined } })
  }
  // 并行拉取：钱包数据与审核中报名单互不依赖，串行会放大远程库延迟
  // 渠道开关单独一路：拉不到（如 403）不阻塞页面，isChannelEnabled 会按默认全开兜底
  // 售后闸门同样单独一路：拉不到只当无进行中售后，不阻塞钱包页
  Promise.all([refreshAll(), loadHistory('transactions', 1), fetchReviewClaims(), fetchRechargeData(), fetchDepositData(), withdrawalSettings.fetchChannels(), fetchAfterSaleGuard()])
  syncCountdown()
})

watch(() => authStore.sessionGeneration, () => {
  // 登出或切换账号后，旧请求即使返回签名表单也不能再发起支付。
  rechargeFlow.dispose()
  historyRequestIds.recharges++
  historyLoaded.value.recharges = false
  newRecharge.value = null
  rechargeNotice.value = null
  paidTrade.value = ''
  copyResult.value = null
  showRechargeModal.value = false
}, { flush: 'sync' })

onUnmounted(() => {
  requestId++
  rechargeFlow.dispose()
  document.removeEventListener('visibilitychange', refreshVisiblePayment)
  window.removeEventListener('payment-policy-changed', refreshPayment)
  if (countdownTimer) window.clearInterval(countdownTimer)
  if (showWithdrawalModal.value) document.body.style.overflow = previousBodyOverflow
})
</script>

<template>
  <div class="page-shell wallet-shell space-y-4 sm:space-y-6">
    <!-- 顶部余额卡：与保证金卡同一视觉语言（2026-12-18 老板要求：优雅/简洁/高效） -->
    <section class="surface-card border-primary/30 p-3 sm:p-4">
      <div class="flex items-center gap-2.5">
        <div class="min-w-0 flex-1">
          <h1 class="text-[11px] font-normal leading-4 text-ink-3">我的钱包 · 可用余额</h1>
          <p class="whitespace-nowrap text-lg font-semibold leading-6 tabular-nums text-ink-1 sm:text-xl">{{ formatPrice(walletInfo.available_balance) }}</p>
        </div>
        <div class="flex items-center gap-2">
          <button
            v-if="rechargeConfig.enabled"
            type="button"
            :disabled="submittingRecharge"
            class="btn-primary min-h-[36px] !px-2.5 text-[11px] sm:min-h-[40px] sm:!px-3 sm:text-xs"
            @click="openRecharge"
          >充值</button>
          <button
            type="button"
            ref="withdrawModalTrigger"
            :disabled="paymentLoading"
            class="btn-primary min-h-[36px] !px-2.5 text-[11px] sm:min-h-[40px] sm:!px-3 sm:text-xs"
            @click="openWithdrawal"
          >申请提现</button>
        </div>
      </div>

      <div class="mt-2 grid grid-cols-3 gap-2">
        <div class="rounded-tile bg-surface-2 px-2 py-1.5">
          <p class="text-[10px] leading-4 text-ink-3">冻结金额</p>
          <p class="truncate text-xs font-semibold tabular-nums leading-5 text-warning">{{ formatPrice(walletInfo.frozen_balance) }}</p>
        </div>
        <div class="rounded-tile bg-surface-2 px-2 py-1.5">
          <p class="text-[10px] leading-4 text-ink-3">累计收入</p>
          <p class="truncate text-xs font-semibold tabular-nums leading-5 text-success">{{ formatPrice(walletInfo.total_income) }}</p>
        </div>
        <div class="rounded-tile bg-surface-2 px-2 py-1.5">
          <p class="text-[10px] leading-4 text-ink-3">累计提现</p>
          <p class="truncate text-xs font-semibold tabular-nums leading-5 text-ink-1">{{ formatPrice(walletInfo.total_withdrawn) }}</p>
        </div>
      </div>
      <div class="mt-2 flex items-center gap-2 border-t border-line-1 pt-1">
        <svg class="h-5 w-5 shrink-0 text-ink-2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 3 4 6v6c0 4 4 7 8 9 4-2 8-5 8-9V6l-8-3Z" />
          <path v-if="canWithdraw(paymentStatus)" d="m8.5 12 2.4 2.4 4.6-5" />
        </svg>
        <span class="text-sm font-medium text-ink-1">支付密码</span>
        <span v-if="paymentReady" class="min-w-0 flex-1 text-xs text-ink-2">
          <template v-if="!paymentStatus">加载失败</template>
          <template v-else-if="!paymentStatus.enabled">暂不受理新提现</template>
          <template v-else-if="paymentStatus.state === 'unset'">首次提现前需设置</template>
          <template v-else-if="paymentStatus.state === 'reset_required'">待重新设置</template>
          <template v-else>已设置</template>
        </span>
        <button
          type="button" class="btn-ghost ml-auto min-h-[44px] shrink-0 !px-2 text-sm"
          :disabled="paymentLoading" :aria-label="paymentAction + '支付密码'" @click="managePayment"
        >{{ paymentAction }}</button>
      </div>
    </section>
    <teleport to="body">
      <div v-if="withdrawalBanNotice" class="modal-scrim modal-scrim--sheet" @click.self="withdrawalBanNotice = ''">
        <div class="modal-card modal-sheet !max-w-[400px]" role="alertdialog" aria-modal="true" aria-labelledby="withdraw-ban-title" @keydown.esc="withdrawalBanNotice = ''">
          <h3 id="withdraw-ban-title" class="text-lg font-semibold text-ink-1">当前账户已被限制提现</h3>
          <p class="mt-3 whitespace-pre-wrap break-words text-sm text-ink-1">限制原因：{{ withdrawalBanNotice }}</p>
          <p class="mt-2 text-sm text-ink-2">如有疑问，请联系平台客服。</p>
          <button type="button" class="btn-primary mt-5 min-h-11 w-full" @click="withdrawalBanNotice = ''">我知道了</button>
        </div>
      </div>
    </teleport>
    <PaymentPasswordModal
      v-if="paymentModal" :status="paymentStatus" :initial-error="paymentModal.initialError"
      :continue-withdrawal="paymentModal.continueWithdrawal"
      @close="paymentModal = null" @refresh="refreshPayment" @saved="paymentSaved"
    />

    <!-- 保证金：顶部中等密度卡（2026-12-18 老板：移到顶部，高度约为原长卡的一半；
         余额/档位/可用余额/三项权益都在，转入转回仍在弹层，避免撑回长表单） -->
    <section
      v-if="showDepositCard"
      class="surface-card border-primary/30 p-3 sm:p-4"
    >
      <div class="flex items-center gap-2.5">
        <div class="min-w-0 flex-1">
          <p class="whitespace-nowrap text-[11px] leading-4 text-ink-3">保证金余额</p>
          <p class="whitespace-nowrap text-lg font-semibold leading-6 tabular-nums text-ink-1 sm:text-xl">{{ formatPrice(depositOverview?.deposit_balance) }}</p>
        </div>
        <span class="tag shrink-0">{{ depositTierText }}</span>
        <router-link :to="{ name: 'deposit' }" class="shrink-0 text-[11px] font-semibold text-primary hover:underline">权益 →</router-link>
        <button
          type="button"
          ref="depositModalTrigger"
          class="btn-secondary min-h-[36px] shrink-0 !px-2.5 text-[11px] sm:min-h-[40px] sm:!px-3 sm:text-xs"
          @click="openDepositModal"
        >管理</button>
      </div>

      <div class="mt-2 grid grid-cols-3 gap-2">
        <div class="rounded-tile bg-surface-2 px-2 py-1.5">
          <p class="text-[10px] leading-4 text-ink-3">免冻结赔付金</p>
          <p class="truncate text-xs font-semibold leading-5 text-ink-1">{{ depositOverview?.exempt_compensation ? '是' : '否' }}</p>
        </div>
        <div class="rounded-tile bg-surface-2 px-2 py-1.5">
          <p class="text-[10px] leading-4 text-ink-3">接单等待</p>
          <p class="truncate text-xs font-semibold tabular-nums leading-5 text-ink-1">{{ depositWaitText }}</p>
        </div>
        <div class="rounded-tile bg-surface-2 px-2 py-1.5">
          <p class="text-[10px] leading-4 text-ink-3">结账时效</p>
          <p class="truncate text-xs font-semibold tabular-nums leading-5 text-ink-1">{{ depositSettleText }}</p>
        </div>
      </div>


    </section>

    <div v-if="withdrawMessage.type === 'success' && withdrawMessage.text" class="message-success">
      {{ withdrawMessage.text }}
    </div>

    <!-- 账户与订单：一张卡 + 卡内四页签（交易中订单 / 资金流水 / 充值记录 / 提现记录） -->
    <section class="surface-card p-4 sm:p-5">
      <div class="flex items-center justify-between gap-2">
        <h2 ref="rechargeList" tabindex="-1" class="scroll-mt-20 text-lg font-semibold text-ink-1 sm:text-xl">账户与订单</h2>
        <button
          type="button"
          class="btn-ghost min-h-[40px] shrink-0 !px-3 text-xs"
          :disabled="walletPanelLoading || submittingRecharge"
          @click="refreshWalletPanel"
        >{{ walletPanelLoading ? '加载中…' : '刷新' }}</button>
      </div>

      <div class="-mx-1 mt-2 overflow-x-auto px-1" style="scrollbar-width: none">
        <div class="tab-bar w-max flex-nowrap" role="group" aria-label="账户与订单分类">
          <button
            v-for="tab in walletPanelTabs"
            :key="tab.id"
            type="button"
            class="shrink-0 !px-2.5 !py-1 text-[11px]"
            :class="walletPanelTab === tab.id ? 'tab-pill-active' : 'tab-pill'"
            :aria-pressed="walletPanelTab === tab.id"
            :disabled="submittingRecharge && tab.id !== walletPanelTab"
            @click="switchWalletPanel(tab.id)"
          >{{ tab.label }}</button>
        </div>
      </div>

      <div v-if="walletPanelTab === 'claims'" class="mt-3">
        <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <p class="text-xs leading-5 text-ink-3">进行中的订单与已提交结束汇报、等待审核结算的订单都会显示在这里。</p>
          <div class="flex flex-wrap gap-2 text-xs font-semibold tabular-nums">
            <span v-if="pendingReviewClaims.length" class="tag !bg-warning-soft !text-warning">{{ pendingReviewClaims.length }} 单待审核</span>
            <span v-if="pendingSettlementClaims.length" class="tag !bg-info-soft !text-info">{{ pendingSettlementClaims.length }} 单待自动结算</span>
          </div>
        </div>
      <div v-if="reviewLoading" class="mt-4 space-y-2" aria-busy="true">
        <div v-for="n in 2" :key="`review-skeleton-${n}`" class="skeleton h-14 !rounded-tile"></div>
      </div>
      <div v-else-if="!reviewClaims.length" class="empty-state mt-4">
        <div class="empty-state__icon" aria-hidden="true">📭</div>
        <h4 class="empty-state__title">暂无交易中的订单</h4>
        <p class="empty-state__copy">接单后会在这里看到进行中、待审核与待结算的订单。</p>
      </div>
      <ul v-else class="mt-4 space-y-2">
        <li v-for="claim in reviewClaims" :key="claim.id" class="claims-item">
          <router-link :to="{ name: 'order-detail', params: { id: claim.order?.id || claim.order_id } }" class="flex items-center justify-between gap-3">
            <div class="min-w-0">
              <p class="truncate text-sm font-semibold text-ink-1">{{ claim.order?.title || claim.order?.game_name || '代练订单' }}</p>
              <p class="mt-1 text-xs text-ink-3">
                订单 #{{ claim.order?.id || claim.order_id }} · 接单记录 #{{ claim.id }} · {{ claim.order?.game_name || '' }}<template v-if="claim.delivered_at"> · 交付于 {{ formatDateTime(claim.delivered_at) }}</template>
              </p>
            </div>
            <div class="shrink-0 text-right">
              <p class="text-sm font-semibold tabular-nums text-price">{{ claim.order ? formatOrderPrice(claim.order) : formatPrice(0) }}</p>
              <p :class="['mt-0.5 text-xs', getClaimSettlementMeta(claim, now.value).tagClass]">{{ getClaimSettlementMeta(claim, now.value).label }}</p>
              <p v-if="getClaimSettlementMeta(claim, now.value).isPendingSettlement && claim.settlement_due_at" class="mt-1 text-xs text-ink-3">
                预计 {{ formatDateTime(claim.settlement_due_at) }} 自动结算
              </p>
              <p v-if="getClaimSettlementMeta(claim, now.value).countdown" class="mt-1 text-xs text-ink-3">
                {{ formatDateTime(claim.settlement_due_at) }} 自动入账
              </p>
            </div>
          </router-link>
        </li>
      </ul>
      <div v-if="!reviewLoading && reviewPagination.pages > 1" class="mt-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <p class="text-sm text-ink-2">
          {{ reviewPagination.page }} / {{ reviewPagination.pages }} · {{ formatCount(reviewPagination.total) }} 单
        </p>
        <div class="flex items-center gap-2">
          <button class="btn-secondary !px-4 !py-2" :disabled="reviewPagination.page <= 1" @click="handleReviewPage(reviewPagination.page - 1)">上一页</button>
          <button class="btn-secondary !px-4 !py-2" :disabled="reviewPagination.page >= reviewPagination.pages" @click="handleReviewPage(reviewPagination.page + 1)">下一页</button>
        </div>
      </div>
      </div>

      <div v-else class="mt-3">
      <div
        :id="`wallet-history-panel-${activeHistoryFilter}`"
        class="mt-3 min-w-0"
        role="region"
        aria-label="账户记录列表"
        aria-live="polite"
      >
        <div v-if="historyError" class="message-error mb-3 flex flex-wrap items-center justify-between gap-2">
          <span>{{ historyError }}</span>
          <button type="button" class="filter-pill shrink-0" :disabled="historyLoading" @click="refreshWalletHistory">重试</button>
        </div>

        <template v-if="activeHistoryFilter === 'transactions'">
          <div v-if="walletStore.transactionsLoading" aria-busy="true">
            <div class="wallet-history-progress" role="status" aria-label="正在加载记录"><span></span></div>
          </div>

          <div v-else-if="!transactions.length" class="empty-state">
            <div class="empty-state__icon" aria-hidden="true">🧾</div>
            <h3 class="empty-state__title">暂无流水记录</h3>
            <p class="empty-state__copy">接单收入、提现和调账都会记录在这里。</p>
          </div>

          <div v-else class="space-y-2">
            <article
              v-for="item in transactions"
              :key="item.id"
              class="info-tile !p-3 transition-colors duration-base hover:bg-surface-3 sm:!p-4"
            >
              <div class="flex items-center justify-between gap-3">
                <div class="flex min-w-0 items-center gap-2">
                  <span class="tag flex-none">{{ getTransactionTypeLabel(item.type) }}</span>
                  <p class="truncate text-sm text-ink-2">{{ item.remark || '—' }}</p>
                </div>
                <p class="shrink-0 text-base font-semibold tabular-nums sm:text-lg" :class="transactionAmountClass(item)">
                  {{ transactionAmountText(item) }}
                </p>
              </div>
              <div class="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-ink-3">
                <p>{{ formatDateTime(item.created_at) }}</p>
                <p>变动后 {{ formatPrice(item.balance_after) }}</p>
              </div>
            </article>
          </div>

          <div v-if="transactionsPagination.pages > 1" class="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p class="text-sm text-ink-2">
              {{ transactionsPagination.page }} / {{ transactionsPagination.pages }} · {{ formatCount(transactionsPagination.total) }} 条
            </p>
            <div class="flex items-center gap-2">
              <button class="btn-secondary min-h-[44px] !px-4" :disabled="transactionsPagination.page <= 1" @click="handleTransactionsPage(transactionsPagination.page - 1)">上一页</button>
              <button class="btn-secondary min-h-[44px] !px-4" :disabled="transactionsPagination.page >= transactionsPagination.pages" @click="handleTransactionsPage(transactionsPagination.page + 1)">下一页</button>
            </div>
          </div>
        </template>

        <template v-else-if="activeHistoryFilter === 'recharges'">
          <div v-if="paidTrade" role="status" class="message-success mb-3 break-all">充值已到账 · {{ paidTrade }}</div>
          <div v-if="rechargeNotice && !rechargeNotice.tradeNo" class="message-warning mb-3">
            {{ rechargeNotice.code }} · {{ rechargeNotice.text }}
          </div>
          <div v-if="walletStore.myRechargesLoading" aria-busy="true">
            <div class="wallet-history-progress" role="status" aria-label="正在加载记录"><span></span></div>
          </div>

          <div v-if="!myRecharges.length && !walletStore.myRechargesLoading && !historyError" class="empty-state">
            <div class="empty-state__icon" aria-hidden="true">💳</div>
            <h3 class="empty-state__title">暂无充值记录</h3>
            <p class="empty-state__copy">充值订单创建后，支付状态会显示在这里。</p>
          </div>

          <div v-else-if="myRecharges.length" class="space-y-3">
            <article
              v-for="item in myRecharges"
              :key="item.trade_no || item.id"
              class="info-tile min-w-0 !p-3 text-xs leading-5 text-ink-2 sm:!p-4"
            >
              <div class="flex flex-wrap items-center gap-2">
                <p class="break-all text-base font-semibold tabular-nums text-price sm:text-lg">{{ formatPrice(item.payable_amount ?? item.amount) }}</p>
                <span v-if="item.payable_amount != null && Number(item.payable_amount) !== Number(item.amount)" class="text-xs text-ink-2">面额 {{ formatPrice(item.amount) }}</span>
                <span :class="['tag shrink-0', getRechargeStatusMeta(item.status).tagClass]">
                  {{ getRechargeStatusMeta(item.status).label }}
                </span>
                <button
                  v-if="item.canPay"
                  type="button" class="btn-primary btn-compact ml-auto shrink-0"
                  :disabled="submittingRecharge" @click="rechargeFlow.query(item, true)"
                >{{ item.payLabel }}</button>
              </div>
              <div class="mt-1 flex flex-wrap items-center gap-x-2">
                <p class="min-w-0 break-all">{{ getRechargeMethodLabel(item.payment_method) }}{{ item.checkout_mode === 'QR' ? '扫码' : '' }} · 单号 <span class="select-all tabular-nums text-ink-1">{{ item.trade_no || '-' }}</span></p>
                <button
                  v-if="item.trade_no" type="button" class="btn-ghost btn-compact min-w-[44px] !px-1 !text-xs"
                  aria-label="复制订单号" @click="copyTradeNo(item.trade_no)"
                >{{ copyResult?.tradeNo === item.trade_no && copyResult.copied ? '已复制' : item.notice ? '复制订单号' : '复制' }}</button>
                <span v-if="copyResult && copyResult.tradeNo === item.trade_no && !copyResult.copied" class="text-warning">请长按或选中单号手动复制</span>
                <p v-if="item.created_at" class="sm:ml-auto">创建于 {{ formatDateTime(item.created_at) }}</p>
              </div>
              <p v-if="item.paid_at" class="mt-1">到账于 {{ formatDateTime(item.paid_at) }}</p>
              <template v-if="item.status === 'PENDING'">
                <div v-if="item.notice" class="mt-2 !p-2 !text-[13px]" :class="item.notice.code ? 'message-warning' : 'message-info'">
                  <span v-if="item.notice.code" class="font-semibold">{{ item.notice.code }} · </span>{{ item.notice.text }}
                </div>
                <div class="mt-1 flex flex-wrap items-center justify-between gap-x-2">
                  <p v-if="item.expired && item.notice?.code !== 'PAY-006'" class="text-warning">本地支付入口已过期，不影响已付款订单到账。</p>
                  <p v-else-if="!item.expired && item.deadline" class="flex flex-wrap gap-x-2 tabular-nums">
                    <span>支付截止（北京时间）{{ item.deadline }}</span>
                    <span class="font-medium text-warning" aria-live="off">剩余 {{ item.countdown }}</span>
                  </p>
                  <button
                    v-if="item.trade_no" type="button" class="btn-ghost btn-compact ml-auto shrink-0 !px-1"
                    :disabled="submittingRecharge" @click="rechargeFlow.query(item)"
                  >{{ item.action === 'check' ? '检查中…' : '检查支付状态' }}</button>
                </div>
                <p v-if="item.canPay || item.notice">
                  已扣款请先查状态，不要重复付款。
                  <template v-if="item.canPay && item.checkout_mode === 'QR'">点击“立即支付”可重新打开有效二维码。</template>
                  <template v-else-if="item.canPay">再次支付会打开新收银台，请勿在旧收银台付款。</template>
                </p>
              </template>
            </article>
          </div>

          <div v-if="myRechargesPagination.pages > 1" class="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p class="text-sm text-ink-2">
              {{ myRechargesPagination.page }} / {{ myRechargesPagination.pages }} · {{ formatCount(myRechargesPagination.total) }} 条
            </p>
            <div class="flex items-center gap-2">
              <button class="btn-secondary min-h-[44px] !px-4" :disabled="submittingRecharge || historyLoading || myRechargesPagination.page <= 1" @click="handleRechargesPage(myRechargesPagination.page - 1)">上一页</button>
              <button class="btn-secondary min-h-[44px] !px-4" :disabled="submittingRecharge || historyLoading || myRechargesPagination.page >= myRechargesPagination.pages" @click="handleRechargesPage(myRechargesPagination.page + 1)">下一页</button>
            </div>
          </div>
        </template>

        <template v-else>
          <div v-if="walletStore.myWithdrawalsLoading" aria-busy="true">
            <div class="wallet-history-progress" role="status" aria-label="正在加载记录"><span></span></div>
          </div>

          <div v-else-if="!myWithdrawals.length" class="empty-state">
            <div class="empty-state__icon" aria-hidden="true">💸</div>
            <h3 class="empty-state__title">暂无提现记录</h3>
            <p class="empty-state__copy">提交提现申请后，审核进度会显示在这里。</p>
          </div>

          <div v-else class="space-y-2">
            <article
              v-for="item in myWithdrawals"
              :key="item.id"
              class="info-tile !p-3 transition-colors duration-base hover:bg-surface-3 sm:!p-4"
            >
              <div class="flex items-center justify-between gap-3">
                <p class="text-base font-semibold tabular-nums text-price">{{ formatPrice(item.amount) }}</p>
                <span :class="['tag shrink-0', getWithdrawalStatusTagClass(item.status)]">
                  {{ getWithdrawalStatusLabel(item.status) }}
                </span>
              </div>
              <div class="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-ink-3">
                <p class="min-w-0 truncate text-ink-2">
                  {{ getChannelLabel(item.channel) }} · {{ item.account_name || '-' }} · {{ item.account_no || '-' }}
                </p>
                <p class="shrink-0">申请于 {{ formatDateTime(item.created_at) }}</p>
              </div>
              <p v-if="Number(item.fee_amount) > 0" class="mt-1.5 text-xs tabular-nums text-ink-2">
                手续费 {{ formatPrice(item.fee_amount) }}（{{ Number(item.fee_rate) }}%）· 实际到账 {{ formatPrice(item.net_amount) }}
              </p>
              <p v-if="item.paid_at" class="mt-1.5 text-xs text-ink-3">打款于 {{ formatDateTime(item.paid_at) }}</p>
              <div v-if="item.status === 'REJECTED' && item.reject_reason" class="message-error mt-2">
                驳回原因：{{ item.reject_reason }}
              </div>
              <div v-if="item.payment_reference && ['APPROVED', 'PAID'].includes(item.status)" class="message-info mt-2">
                打款流水号：{{ item.payment_reference }}
              </div>
            </article>
          </div>

          <div v-if="myWithdrawalsPagination.pages > 1" class="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p class="text-sm text-ink-2">
              {{ myWithdrawalsPagination.page }} / {{ myWithdrawalsPagination.pages }} · {{ formatCount(myWithdrawalsPagination.total) }} 条
            </p>
            <div class="flex items-center gap-2">
              <button class="btn-secondary min-h-[44px] !px-4" :disabled="myWithdrawalsPagination.page <= 1" @click="handleWithdrawalsPage(myWithdrawalsPagination.page - 1)">上一页</button>
              <button class="btn-secondary min-h-[44px] !px-4" :disabled="myWithdrawalsPagination.page >= myWithdrawalsPagination.pages" @click="handleWithdrawalsPage(myWithdrawalsPagination.page + 1)">下一页</button>
            </div>
          </div>
        </template>
      </div>
      </div>
    </section>

    <!-- 保证金管理弹层：转入 / 转回 + 档位权益摘要 -->
    <teleport to="body">
      <div v-if="showDepositModal" class="modal-scrim modal-scrim--sheet" @click.self="closeDepositModal">
        <div class="modal-card modal-sheet !max-w-[520px]" role="dialog" aria-modal="true" aria-label="保证金管理">
          <div class="flex items-center justify-between gap-3">
            <h3 class="text-lg font-semibold text-ink-1">保证金管理</h3>
            <button type="button" class="btn-ghost !min-h-[44px] !px-3" :disabled="depositModalBusy" @click="closeDepositModal">关闭</button>
          </div>
          <p class="mt-1 text-sm text-ink-3">
            当前保证金 {{ formatPrice(depositOverview?.deposit_balance) }} · 档位 {{ depositTierText }}
          </p>
          <p class="mt-1 text-xs text-ink-3">
            接单等待 {{ depositWaitText }} · 免冻结赔付金 {{ depositOverview?.exempt_compensation ? '是' : '否' }} · 结账 {{ depositSettleText }}
          </p>

          <div v-if="depositMessage.text" class="mt-3" :class="messageClass(depositMessage.type)">
            {{ depositMessage.text }}
          </div>

    <div class="mt-4 grid max-w-3xl gap-4 sm:grid-cols-2">
            <form v-if="depositOverview?.enabled" class="grid content-start gap-3" @submit.prevent="submitDepositTransfer">
              <div>
                <label class="label" for="deposit-amount">转入保证金（元）</label>
                <input
                  id="deposit-amount"
                  v-model="depositForm.amount"
                  type="number"
                  min="0.01"
                  step="0.01"
                  class="input min-h-[44px]"
                  :class="{ 'input-error': depositError }"
                  placeholder="例如 100"
                />
                <p v-if="depositError" class="mt-2 text-xs text-danger">{{ depositError }}</p>
                <p class="helper-text">从可用余额转入，转入后即冻结。</p>
              </div>
              <button
                class="btn-primary min-h-[44px]"
                :disabled="submittingDeposit || walletStore.depositSubmitting"
              >
                {{ submittingDeposit ? '转入中...' : '转入保证金' }}
              </button>
            </form>
            <p v-else class="text-sm text-ink-3">保证金功能未开启，暂时不能缴纳。</p>

            <form v-if="hasDepositBalance" class="grid content-start gap-3" @submit.prevent="submitDepositReturn">
              <div>
                <label class="label" for="deposit-return-amount">转回余额（元）</label>
                <input
                  id="deposit-return-amount"
                  v-model="depositReturnForm.amount"
                  type="number"
                  min="0.01"
                  step="0.01"
                  class="input min-h-[44px]"
                  :class="{ 'input-error': depositReturnError }"
                  :disabled="!depositOverview?.can_return"
                  placeholder="例如 100"
                />
                <p v-if="depositReturnError" class="mt-2 text-xs text-danger">{{ depositReturnError }}</p>
                <p v-if="!depositOverview?.can_return && depositOverview?.return_block_reason" class="mt-2 text-xs text-warning">
                  {{ depositOverview.return_block_reason }}
                </p>
                <p v-else class="helper-text">
                  转回后保证金减少，档位权益会随之变化。最后一单完结后冷却
                  {{ depositOverview?.return_cooldown_days || 7 }} 天即可转回。
                </p>
              </div>
              <button
                class="btn-secondary min-h-[44px]"
                :disabled="!depositOverview?.can_return || submittingDepositReturn || walletStore.depositSubmitting"
              >
                {{ submittingDepositReturn ? '转回中...' : '转回余额' }}
              </button>
            </form>
          </div>
          <router-link :to="{ name: 'deposit' }" class="mt-4 inline-flex text-sm text-primary hover:underline">查看全部档位权益 →</router-link>
        </div>
      </div>
    </teleport>

    <teleport to="body">
      <div v-if="showRechargeIssue && rechargeNotice" class="modal-scrim modal-scrim--sheet"
        @click.self="showRechargeIssue = false" @keydown.esc.prevent="showRechargeIssue = false">
        <section ref="issueDialog" role="alertdialog" aria-modal="true" tabindex="-1"
          aria-labelledby="checkout-title" aria-describedby="checkout-message" class="modal-card modal-sheet !max-w-[440px]">
          <div class="flex items-center justify-between gap-2">
            <h3 id="checkout-title" class="text-xl font-semibold text-ink-1">
              {{ ['PAY-002', 'PAY-003', 'PAY-004'].includes(rechargeNotice.code) ? '支付页面未正常打开' : '请核对充值状态' }}
            </h3>
            <button type="button" class="btn-ghost min-h-[44px] !px-2" @click="showRechargeIssue = false">关闭</button>
          </div>
          <p id="checkout-message" class="mt-1 text-sm leading-6 text-ink-2">{{ rechargeNotice.text }}</p>
          <div class="mt-3 rounded-tile bg-surface-2 px-3 py-2 text-sm text-ink-2">
            <p v-if="issueOrder" class="flex items-center justify-between gap-2">
              <strong class="text-base text-ink-1">{{ formatPrice(issueOrder.amount) }} · {{ getRechargeMethodLabel(issueOrder.payment_method) }}</strong>
              <span class="font-mono text-xs text-warning">{{ rechargeNotice.code }}</span>
            </p>
            <div class="flex items-center justify-between gap-1">
              <span class="select-all break-all text-xs">{{ rechargeNotice.tradeNo }}</span>
              <button type="button" class="btn-ghost min-h-[44px] shrink-0 !px-1 text-xs" @click="copyTradeNo(rechargeNotice.tradeNo)">
                {{ copyResult?.tradeNo === rechargeNotice.tradeNo ? (copyResult.copied ? '已复制' : '请长按复制') : '复制单号' }}
              </button>
            </div>
          </div>
          <p class="mt-3 text-sm leading-6 text-ink-1">订单已保留。已扣款请勿重复支付。<template v-if="issueOrder?.checkout_mode !== 'QR'">如需重试，请先关闭之前的收银台。</template></p>
          <div v-if="issueOrder" class="mt-4 flex gap-2">
            <button type="button" class="btn-secondary min-h-[44px] flex-1" @click="rechargeFlow.query(issueOrder)">检查支付状态</button>
            <button v-if="issueOrder.canPay" type="button" class="btn-primary min-h-[44px] flex-1" @click="rechargeFlow.query(issueOrder, true)">重新支付</button>
          </div>
        </section>
      </div>
    </teleport>

    <PaymentCheckout v-if="qrCheckout" :checkout="qrCheckout" :now="now" :copy-result="copyResult"
      @close="rechargeFlow.closeQr" @check="rechargeFlow.checkQr(true)" @copy="copyTradeNo" />

    <!-- 充值弹窗：点「充值」按钮后在这里填写金额与支付方式 -->
    <teleport to="body">
      <div v-if="showRechargeModal" class="modal-scrim modal-scrim--sheet" @click.self="closeRecharge">
        <div class="modal-card modal-sheet !max-w-[440px]" role="dialog" aria-modal="true" aria-label="充值">
          <div class="flex items-center justify-between gap-3">
            <h3 class="text-lg font-semibold text-ink-1">充值</h3>
            <button type="button" class="btn-ghost !min-h-[44px] !px-3" :disabled="submittingRecharge" @click="closeRecharge">关闭</button>
          </div>

          <p class="mt-1 text-sm text-ink-3">
            当前余额 {{ formatPrice(walletInfo.available_balance) }}，充值后自动计入可用余额。
          </p>

          <div v-if="rechargeMessage.text" class="mt-4" :class="messageClass(rechargeMessage.type)">
            {{ rechargeMessage.text }}
          </div>

          <form class="mt-5 grid gap-5" @submit.prevent="submitRecharge">
            <div>
              <label class="label" for="recharge-amount">充值金额（元）</label>
              <input
                id="recharge-amount"
                v-model="rechargeForm.amount"
                type="number"
                :min="rechargeConfig.min_amount"
                step="0.01"
                class="input min-h-[44px]"
                :class="{ 'input-error': rechargeError }"
                :placeholder="`最低 ${rechargeConfig.min_amount} 元`"
              />
            </div>

            <div>
              <label class="label" for="recharge-method">支付方式</label>
              <select id="recharge-method" v-model="rechargeForm.paymentMethod" class="input min-h-[44px]">
                <option v-for="method in rechargeConfig.pay_methods" :key="method.type" :value="method.type">
                  {{ method.name }}
                </option>
              </select>
            </div>

            <div>
              <p v-if="rechargeError" class="mb-3 text-xs text-danger">{{ rechargeError }}</p>
              <button
                class="btn-primary w-full py-3"
                :disabled="submittingRecharge || walletStore.submitting || !rechargeConfig.pay_methods.length"
              >
                {{ submittingRecharge ? (inlineCheckout ? '获取二维码中…' : '提交中...') : '立即充值' }}
              </button>
              <p class="helper-text">{{ inlineCheckout ? `提交后在本站显示${getRechargeMethodLabel(rechargeForm.paymentMethod)}二维码，付款后自动核对到账。` : '提交后跳转到支付页面完成付款，到账后金额自动计入余额。' }}</p>
            </div>
          </form>
        </div>
      </div>
    </teleport>

    <!-- 提现表单收进弹层，钱包首页只保留余额和申请入口。 -->
    <teleport to="body">
      <div
        v-if="showWithdrawalModal"
        class="modal-scrim modal-scrim--sheet"
        @click.self="closeWithdrawal"
        @keydown.esc.prevent="closeWithdrawal"
      >
        <div class="modal-card modal-sheet !max-w-[560px]" role="dialog" aria-modal="true" aria-labelledby="withdrawal-modal-title" tabindex="-1">
          <div class="flex items-center justify-between gap-3">
            <h3 id="withdrawal-modal-title" class="text-lg font-semibold text-ink-1">申请提现</h3>
            <button type="button" class="btn-ghost !min-h-[44px] !px-3" :disabled="withdrawalModalBusy" @click="closeWithdrawal">关闭</button>
          </div>

          <p class="mt-1 text-sm text-ink-2">
            可用余额 {{ formatPrice(walletInfo.available_balance) }}。申请金额将暂时冻结，审核通过后打款。
          </p>
          <p v-if="withdrawQuotaNotice.text" class="mt-2 text-[13px] leading-5" :class="withdrawQuotaNotice.blocked ? 'text-warning' : 'text-primary'">
            {{ withdrawQuotaNotice.text }}
          </p>

          <div v-if="afterSaleWithdrawBlocked" class="message-warning mt-4">
            售后处理中，暂不能提现，请等待售后结案
            <button
              v-if="pendingAfterSale"
              type="button"
              class="btn-ghost ml-2 !px-3 !py-1 !text-xs"
              @click="openAfterSaleOrders"
            >查看售后订单</button>
          </div>

          <form class="mt-3 grid grid-cols-2 gap-3 sm:gap-4" @submit.prevent="submitWithdrawal">
            <div>
              <label class="label" for="withdraw-amount">提现金额（元）</label>
              <input
                id="withdraw-amount"
                ref="withdrawAmountInput"
                v-model="withdrawForm.amount"
                type="number"
                min="1"
                step="1"
                class="input min-h-[44px]"
                :class="{ 'input-error': formErrors.amount }"
                placeholder="至少 1 元，整数"
                @input="formErrors.amount = ''"
              />
              <p v-if="formErrors.amount" class="mt-2 text-xs text-danger">{{ formErrors.amount }}</p>
            </div>

            <div>
              <label class="label" for="withdraw-channel">收款渠道</label>
              <select id="withdraw-channel" v-model="withdrawForm.channel" class="input min-h-[44px]">
                <option v-for="channel in channelOptions" :key="channel.value" :value="channel.value" :disabled="!channel.enabled">
                  {{ channel.label }}
                </option>
              </select>
              <div v-if="currentChannelDisabled" class="message-error mt-2">该收款渠道暂未开放，请选择其他渠道</div>
            </div>

            <div class="col-span-2 sm:col-span-1">
              <label class="label" for="withdraw-account-name">收款人姓名</label>
              <input
                id="withdraw-account-name"
                v-model="withdrawForm.account_name"
                type="text"
                class="input min-h-[44px]"
                :class="{ 'input-error': formErrors.account_name }"
                placeholder="请填写实名收款人"
                @input="formErrors.account_name = ''"
              />
              <p v-if="formErrors.account_name" class="mt-2 text-xs text-danger">{{ formErrors.account_name }}</p>
            </div>

            <div class="col-span-2 sm:col-span-1">
              <label class="label" for="withdraw-account-no">收款账号</label>
              <input
                id="withdraw-account-no"
                v-model="withdrawForm.account_no"
                type="text"
                class="input min-h-[44px]"
                :class="{ 'input-error': formErrors.account_no }"
                placeholder="支付宝 / 微信账号"
                @input="formErrors.account_no = ''"
              />
              <p v-if="formErrors.account_no" class="mt-2 text-xs text-danger">{{ formErrors.account_no }}</p>
            </div>

            <div v-if="showQrcodeUpload" class="col-span-2">
              <label class="label" for="withdraw-qrcode">收款二维码（可选）</label>
              <div v-if="qrcode" class="flex flex-wrap items-center gap-4">
                <img :src="qrcode.url" alt="收款二维码" class="h-24 w-24 rounded-tile border border-line-1 bg-surface-2 object-cover" />
                <button type="button" class="btn-secondary min-h-[44px] !px-4 !py-2" :disabled="qrcodeUploading" @click="removeQrcode">删除二维码</button>
              </div>
              <label
                v-else
                class="flex min-h-[44px] cursor-pointer items-center justify-center gap-2 rounded-button border border-dashed border-line-2 bg-surface-2 text-sm font-medium text-primary transition-colors hover:bg-primary-soft focus-within:ring-2 focus-within:ring-primary"
              >
                <svg aria-hidden="true" class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M12 16V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>
                </svg>
                选择收款码图片
                <input
                  id="withdraw-qrcode" type="file" accept="image/png,image/jpeg,image/webp"
                  class="sr-only" :disabled="qrcodeUploading" @change="handleQrcodeChange"
                />
              </label>
              <p class="mt-1.5 text-xs text-ink-2">支持 PNG、JPEG、WebP，最大 10 MB。管理员可扫码打款。</p>
              <p v-if="qrcodeUploading" class="mt-2 text-sm text-primary">二维码上传中…</p>
              <p v-if="qrcodeError" class="mt-2 text-xs text-danger">{{ qrcodeError }}</p>
            </div>

            <div
              v-if="withdrawalFeeRate > 0 && withdrawalAmountValue > 0"
              class="rounded-tile border border-line-1 bg-surface-2 p-3 text-sm col-span-2"
            >
              <div class="flex items-center justify-between gap-3">
                <span class="text-ink-2">提现金额</span>
                <span class="tabular-nums text-ink-1">{{ formatPrice(withdrawalAmountValue) }}</span>
              </div>
              <div class="mt-2 flex items-center justify-between gap-3">
                <span class="text-ink-2">手续费（{{ withdrawalFeeRate }}%）</span>
                <span class="tabular-nums text-warning">-{{ formatPrice(withdrawalFeeAmount) }}</span>
              </div>
              <div class="mt-2 flex items-center justify-between gap-3 border-t border-line-1 pt-2">
                <span class="font-semibold text-ink-1">实际到账</span>
                <span class="font-semibold tabular-nums text-price">{{ formatPrice(withdrawalNetAmount) }}</span>
              </div>
            </div>

            <div class="col-span-2">
              <div class="flex items-center justify-between gap-3">
                <label class="label !mb-0" for="withdraw-payment-password">支付密码</label>
                <button type="button" class="btn-ghost min-h-[44px] !px-2 text-xs" :disabled="withdrawalModalBusy || paymentLoading" @click="managePayment">忘记密码？</button>
              </div>
              <input
                id="withdraw-payment-password" v-model="withdrawalPin" inputmode="numeric"
                type="password" maxlength="6" autocomplete="off" placeholder="请输入 6 位数字支付密码"
                class="input min-h-[44px]" :class="{ 'input-error': formErrors.payment_password }"
                :disabled="withdrawalModalBusy" @input="formErrors.payment_password = ''"
              />
              <p v-if="formErrors.payment_password" class="mt-2 text-xs text-danger" role="alert">{{ formErrors.payment_password }}</p>
              <p v-if="withdrawMessage.type === 'error' && withdrawMessage.text" class="message-error mt-3" role="alert">
                {{ withdrawMessage.text }}
              </p>
            </div>
            <div class="col-span-2">
              <button
                class="btn-primary w-full py-3"
                :disabled="withdrawalModalBusy || withdrawQuotaNotice.blocked || afterSaleWithdrawBlocked || currentChannelDisabled"
              >
                {{ submittingWithdrawal ? '提交中...' : '提交申请' }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </teleport>
  </div>
</template>

<style scoped>
/* 审核中订单列表项（与运营台同款卡片样式） */
.claims-item {
  border-radius: 14px;
  border: 1px solid var(--line-1);
  background: var(--surface-2);
  padding: 12px;
}
</style>
