// 真实可解码，但只编码 pay.example.test 的假演示地址，不含支付数据。
import qrImage from './paymentDemoQr.svg'

const amount = '9.90'
const orderNo = 'DEMO-ORDER-001'
const incompleteUrl = `https://pay.example.test/demo?order_no=${orderNo}&amount=${amount}`

export const PAYMENT_DEMO_FIXTURES = {
  defaultState: { qr: 'loading', link: 'valid', hotlink: 'raw' },
  qr: {
    label: '二维码',
    delayMs: 600,
    image: qrImage,
    encodedText: 'https://pay.example.test/demo/scan/DEMO-ORDER-20261229-001',
    states: {
      loading: '正在加载本地示例…',
      ready: '二维码已就绪，仅供展示，扫码只会到假演示域名。',
      error: '二维码加载失败，请重新加载。',
      expired: '二维码已过期，请重新加载。',
    },
  },
  link: {
    label: '支付链接',
    amount,
    orderNo,
    payUrl: `${incompleteUrl}&sign=demo-signature-001`,
    incompleteUrl,
    requiredFields: ['order_no', 'amount', 'sign'],
    states: {
      valid: '链接有效，演示参数齐全。',
      expired: '链接已过期，请切回有效示例。',
      invalid: 'PAY-002 演示：支付链接参数完整性校验失败，缺少 sign。',
      opened: '已模拟打开，未导航或提交表单。',
    },
  },
  hotlink: {
    label: '防盗链',
    rawUrl: 'https://pay.example.test/demo/qr.svg',
    signature: 'demo-signature-002',
    origin: 'http://localhost:3000',
    states: {
      raw: '原始地址，尚未添加演示签名。',
      signed: '已附加假签名，仅作字段展示。',
      forbidden: '模拟 403：访问被拒绝，可重签一次。',
      expired: '模拟签名过期，可重签一次。',
      resignOnce: '已模拟一次重签，请选择重试结果。',
      restored: '重试后已恢复，不再重签。',
      retryExhausted: '重试耗尽，已停止。重置 Demo 可重新演示。',
    },
  },
}
