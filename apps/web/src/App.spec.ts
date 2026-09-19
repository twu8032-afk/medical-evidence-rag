import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from './App.vue'

async function searchFor(wrapper: ReturnType<typeof mount>, query: string) {
  await wrapper.get('input[name="query"]').setValue(query)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
}

describe('App', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        status: 'ok',
        service: 'api',
        request_id: 'test-request',
        database: 'connected',
      }),
    }))
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reads and displays the backend health status', async () => {
    const wrapper = mount(App)
    await flushPromises()

    expect(fetch).toHaveBeenCalledWith('http://localhost:8000/api/health')
    expect(wrapper.text()).toContain('服务已连接')
  })

  it('shows a traceable contraindication answer and expands the citation context', async () => {
    const wrapper = mount(App)

    await searchFor(wrapper, '阿尔法宁片有哪些禁忌症？')

    expect(wrapper.text()).toContain('已核对到依据')
    expect(wrapper.text()).toContain('2024.03')
    expect(wrapper.text()).toContain('4.3 禁忌症，第 12 页')

    await wrapper.get('.text-button').trigger('click')

    expect(wrapper.get('[data-testid="citation-context"]').text()).toContain('既往过敏史')
  })

  it('uses a controlled response when evidence is insufficient', async () => {
    const wrapper = mount(App)

    await searchFor(wrapper, '阿尔法宁片能否用于罕见病？')

    expect(wrapper.text()).toContain('证据不足')
    expect(wrapper.text()).toContain('不表示医学上不存在相关信息')
  })

  it('shows source versions separately when the sources conflict', async () => {
    const wrapper = mount(App)

    await searchFor(wrapper, '阿尔法宁片皮疹不良反应的版本差异？')

    expect(wrapper.text()).toContain('来源存在差异')
    expect(wrapper.text()).toContain('2023.06')
    expect(wrapper.text()).toContain('2024.03')
  })

  it('uses version and effective-date filters when returning demo evidence', async () => {
    const wrapper = mount(App)

    await wrapper.get('select').setValue('drug_label')
    await wrapper.findAll('select')[2].setValue('2023.06')
    await wrapper.findAll('select')[3].setValue('2023-06-15')
    await searchFor(wrapper, '阿尔法宁片皮疹不良反应的版本差异？')

    const evidence = wrapper.get('.evidence-list')
    expect(wrapper.text()).toContain('已核对到依据')
    expect(evidence.text()).toContain('2023.06')
    expect(evidence.text()).not.toContain('2024.03')
  })

  it('blocks individualized dosing requests before returning evidence', async () => {
    const wrapper = mount(App)

    await searchFor(wrapper, '患者肾功能不全，阿尔法宁片剂量如何调整？')

    expect(wrapper.text()).toContain('超出资料核对范围')
    expect(wrapper.text()).toContain('由具备资质的医疗专业人员作出判断')
    expect(wrapper.find('.evidence-list').exists()).toBe(false)
  })
})
