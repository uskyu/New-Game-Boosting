import { afterEach, expect, it, vi } from 'vitest'
import AfterSaleApplyView from '@/views/AfterSaleApplyView.vue'

const upload = vi.hoisted(() => vi.fn())
vi.mock('vue', async importOriginal => ({
  ...await importOriginal(),
  useSSRContext: () => ({ modules: new Set() }),
  onMounted: vi.fn(),
  onUnmounted: vi.fn(),
}))
vi.mock('vue-router', () => ({ useRoute: () => ({ params: { id: '42' } }), useRouter: () => ({}) }))
vi.mock('@/stores/site', () => ({ useSiteStore: () => ({ settings: {} }) }))
vi.mock('@/stores/orders', () => ({ useOrdersStore: () => ({ currentOrder: { id: 42, price: 50 } }) }))
vi.mock('@/stores/afterSales', () => ({ useAfterSalesStore: () => ({ uploadAfterSaleImage: upload }) }))
vi.mock('@/utils/imageCompress', () => ({ compressImageFile: async file => file }))

function mount() {
  const view = AfterSaleApplyView.setup({}, { expose() {} })
  view.loadingOrder.value = false
  upload.mockImplementation(async (id, file) => ({ success: true, data: { url: `/test/${id}/${file.name}` } }))
  return view
}
const png = { name: 'p.png', size: 512, type: 'image/png' }
afterEach(() => upload.mockReset())

it('normal text is untouched and a pasted screenshot is uploaded once for the current order', async () => {
  const view = mount()
  const preventDefault = vi.fn()
  view.pasteProof({ clipboardData: { items: [{ kind: 'string' }] }, preventDefault })
  expect(preventDefault).not.toHaveBeenCalled()
  view.pasteProof({ clipboardData: { items: [{ kind: 'file', getAsFile: () => png }], files: [png] }, preventDefault })
  expect(preventDefault).toHaveBeenCalledTimes(1)
  await vi.waitFor(() => expect(view.images.value).toHaveLength(1))
  expect(upload).toHaveBeenCalledWith('42', png)
  expect(upload).toHaveBeenCalledTimes(1)
})

it('drag, paste and file picker share type, size, busy and count checks', async () => {
  const view = mount()
  view.dropProof({ dataTransfer: { files: [{ ...png, type: 'image/gif' }, { ...png, size: 11 * 1024 * 1024 }] } })
  expect(upload).not.toHaveBeenCalled()
  expect(view.uploadError.value).toContain('10MB')
  view.dropProof({ dataTransfer: { files: Array(10).fill(png) } })
  await view.onPick({ target: { files: [png], value: 'file' } })
  await vi.waitFor(() => expect(view.images.value).toHaveLength(9))
  view.pasteProof({ clipboardData: { files: [png] }, preventDefault: vi.fn() })
  expect(upload).toHaveBeenCalledTimes(9)
  expect(view.uploadError.value).toContain('9 张')
})
