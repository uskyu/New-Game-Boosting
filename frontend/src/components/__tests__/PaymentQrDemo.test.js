import { readFileSync } from 'node:fs'

import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { describe, expect, it } from 'vitest'

import { PAYMENT_DEMO_FIXTURES as demo } from '../../data/paymentDemoFixtures'

const source = readFileSync(new URL('../PaymentQrDemo.vue', import.meta.url), 'utf8')
const { descriptor, errors } = parse(source, { filename: 'PaymentQrDemo.vue' })
const template = descriptor.template.content

describe('PaymentQrDemo 本地状态契约', () => {
  it('编译脚本与单根模板', () => {
    expect(errors).toEqual([])
    const id = 'payment-qr-demo-test'
    const { bindings } = compileScript(descriptor, { id })
    const compiled = compileTemplate({
      source: template,
      filename: 'PaymentQrDemo.vue',
      id,
      compilerOptions: { bindingMetadata: bindings },
    })
    expect(compiled.errors).toEqual([])
    expect(descriptor.template.ast.children.filter((node) => [1, 3].includes(node.type)).map((node) => node.type)).toEqual([1])
  })

  it('三块均提供可见状态、无提交按钮和本地告知', () => {
    expect(template).toContain('仅本地演示：不会创建充值单、不会扣款、不会改变余额')
    for (const key of ['qr', 'link', 'hotlink']) {
      expect(template).toContain(`${demo[key].label}演示`)
      expect(template).toContain(`aria-label="${demo[key].label}状态"`)
    }
    expect(template.match(/role="status" aria-live="polite"/g).length).toBeGreaterThanOrEqual(3)
    for (const button of template.match(/<button\b[^>]*>/g)) expect(button).toContain('type="button"')
    expect(template).toContain('aria-pressed')
    expect(source).toContain('overflow-wrap: anywhere')
    expect(source).toContain('min-height: 44px')
  })

  it('本地二维码带 DEMO 水印，重新加载后可就绪并清理定时器', () => {
    expect(Object.keys(demo.qr.states)).toEqual(['loading', 'ready', 'error', 'expired'])
    expect(demo.qr.image).toMatch(/paymentDemoQr\.svg$/)
    expect(demo.qr.encodedText).toBe('https://pay.example.test/demo/scan/DEMO-ORDER-20261229-001')
    expect(template).toContain(':src="demo.qr.image"')
    expect(template).toContain('重新加载二维码')
    expect(source).toContain('onBeforeUnmount(() => clearTimeout(qrTimer))')
  })

  it('缺少签名的假链接不能打开，复制失败有人工补救文案', () => {
    expect(Object.keys(demo.link.states)).toEqual(['valid', 'expired', 'invalid', 'opened'])
    const valid = new URL(demo.link.payUrl)
    expect(valid.hostname).toBe('pay.example.test')
    expect(valid.searchParams.get('order_no')).toBe(demo.link.orderNo)
    expect(valid.searchParams.get('amount')).toBe(demo.link.amount)
    expect(valid.searchParams.get('sign')).toMatch(/^demo-/)
    expect(new URL(demo.link.incompleteUrl).searchParams.has('sign')).toBe(false)
    expect(demo.link.states.invalid).toContain('PAY-002')
    expect(source).toContain('requiredFields.every')
    expect(source).toContain("if (canOpen.value) state.link = 'opened'")
    expect(template).toContain(':disabled="!canOpen"')
    expect(source).toContain('navigator.clipboard.writeText')
    expect(source).toContain('复制失败')
  })

  it('只允许拒绝或过期状态重签一次，随后选择恢复或耗尽', () => {
    expect(Object.keys(demo.hotlink.states)).toEqual(['raw', 'signed', 'forbidden', 'expired', 'resignOnce', 'restored', 'retryExhausted'])
    expect(source).toContain("['forbidden', 'expired'].includes(state.hotlink)")
    expect(source).toContain("if (canResign.value) state.hotlink = 'resignOnce'")
    expect(template).toContain('Referer/Origin 不是唯一凭证')
    for (const label of ['模拟一次重签', '模拟恢复', '模拟重试耗尽']) expect(template).toContain(label)
  })
})
