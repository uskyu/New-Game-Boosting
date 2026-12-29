import { readFileSync } from 'node:fs'

import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { createMemoryHistory, createRouter } from 'vue-router'
import { describe, expect, it } from 'vitest'

function read(path) {
  return readFileSync(new URL(path, import.meta.url), 'utf8')
}

const view = read('../PaymentQrDemoView.vue')
const router = read('../../router/index.js')
const component = read('../../components/PaymentQrDemo.vue')
const fixture = read('../../data/paymentDemoFixtures.js')
const { descriptor, errors } = parse(view, { filename: 'PaymentQrDemoView.vue' })
const template = descriptor.template.content

describe('dev-only 支付二维码 Demo 页面契约', () => {
  it('脚本和模板可编译，路由视图为单根元素', () => {
    expect(errors).toEqual([])
    const id = 'payment-qr-demo-view-test'
    const { bindings } = compileScript(descriptor, { id })
    const compiled = compileTemplate({
      source: template,
      filename: 'PaymentQrDemoView.vue',
      id,
      compilerOptions: { bindingMetadata: bindings },
    })
    expect(compiled.errors).toEqual([])
    expect(descriptor.template.ast.children.filter((node) => [1, 3].includes(node.type)).map((node) => node.type)).toEqual([1])
  })

  it('仅 DEV 路由表可解析演示页，生产模式回落至 not-found', () => {
    // 仅取路由声明，不执行模块守卫、懒加载或启动应用。
    const table = router.slice(router.indexOf('const devRoutes'), router.indexOf('const router = createRouter'))
    expect(table).toContain('const devRoutes = import.meta.env.DEV')
    expect(table).toContain("import.meta.env.VITE_PAYMENT_DEMO === '1'")
    expect(table).toContain("['127.0.0.1', 'localhost', '[::1]'].includes(window.location.hostname)")
    expect(table).toContain("component: () => import('@/views/PaymentQrDemoView.vue')")
    const routesFor = new Function('dev', 'env', 'host', `${table.replace("import.meta.env.DEV", 'dev').replace("import.meta.env.VITE_PAYMENT_DEMO", 'env').replace("typeof window !== 'undefined'", 'true').replace("window.location.hostname", 'host')}\nreturn routes`)
    for (const [dev, env, host] of [[true, '1', '127.0.0.1'], [true, '', '127.0.0.1'], [true, '1', 'example.com'], [false, '1', '127.0.0.1']]) {
      const instance = createRouter({ history: createMemoryHistory(), routes: routesFor(dev, env, host) })
      const enabled = dev && env === '1' && ['127.0.0.1', 'localhost', '[::1]'].includes(host)
      expect(instance.hasRoute('dev-payment-qr')).toBe(enabled)
      expect(instance.resolve('/__dev/payment-qr').name).toBe(enabled ? 'dev-payment-qr' : 'not-found')
    }
    expect(read('../../App.vue') + read('../../components/AppNavIcon.vue')).not.toMatch(/dev-payment-qr|__dev\/payment-qr|PaymentQrDemo/)
  })

  it('仅使用本地 fixture，无真实支付、鉴权、持久化或对外跳转', () => {
    const source = view + component + fixture
    expect(source).not.toMatch(/axios|@\/(?:utils|stores|api)\/|\/wallet\/recharge|\/admin\/payment|\/storage\/resign|process\.env|import\.meta\.env|secret|VITE_/i)
    expect(source).not.toMatch(/\bfetch\s*\(|XMLHttpRequest|window\.open|\.location\b|router\.push|<form\b|\bhref=|localStorage|sessionStorage/)
    const urls = fixture.replace('xmlns="http://www.w3.org/2000/svg"', '').matchAll(/https?:\/\/([^/:]+)/g)
    for (const [, host] of urls) expect(['pay.example.test', 'localhost']).toContain(host)
    expect(view + component).not.toMatch(/gradient\(|#[0-9a-fA-F]{3,8}\b/)
  })

  it('本地提示、重置、模拟完成以及当前状态摘要保持联动', () => {
    for (const label of ['仅本地演示：不会创建充值单、不会扣款、不会改变余额', '重置 Demo', '模拟完成', '演示已完成', '当前状态摘要']) {
      expect(template).toContain(label)
    }
    expect(template).toContain('role="status" aria-live="polite"')
    expect(template).toContain(':key="resetToken"')
    expect(template).toContain('@status-change="currentStatus = $event"')
    expect(component).toContain("emit('status-change', { ...state })")
    expect(view).toContain('completed.value = false')
    expect(template).toContain('min-h-[44px]')
  })
})
