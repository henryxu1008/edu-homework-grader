// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { computed, onMounted, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import StudentHome from '../app/pages/student/index.vue'

function task(status: string) {
  return { id: status, title: '练习 ' + status, status, due_at: '2026-08-01T00:00:00Z', subject: 'mathematics' }
}

const options = {
  global: {
    stubs: { AppBrand: true, LogoutButton: true, NuxtLink: { template: '<a><slot /></a>' } }
  }
}

describe('student home', () => {
  beforeEach(() => {
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('onMounted', onMounted)
  })
  afterEach(() => { vi.unstubAllGlobals() })

  it('separates tasks the student can act on from those awaiting a teacher', async () => {
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValueOnce({
      pending: [task('submitted_pending_review'), task('overdue'), task('pending')],
      correction_required: [task('correction_pending_review'), task('correction_required')],
      completed: [task('completed')]
    }).mockResolvedValue({ items: [] }))
    const wrapper = mount(StudentHome, options)
    await flushPromises()
    expect(wrapper.get('.list-heading').text()).toContain('还有 2 份')
    expect(wrapper.find('[aria-label="我的错题"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-group="review"] article')).toHaveLength(2)
    expect(wrapper.get('[data-group="correction"]').text()).toContain('开始订正')
    expect(wrapper.get('[data-group="overdue"]').text()).not.toContain('进入作答')
    await wrapper.findAll('.filters button').find(button => button.text().includes('已完成'))!.trigger('click')
    expect(wrapper.findAll('article')).toHaveLength(1)
    expect(wrapper.get('article a').text()).toContain('查看成绩')
    wrapper.unmount()
  })

  it('allows retry after a failed load and shows the real empty state on success', async () => {
    vi.stubGlobal('$fetch', vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({
      pending: [], correction_required: [], completed: []
    }).mockResolvedValue({ items: [] }))
    const wrapper = mount(StudentHome, options)
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('暂时无法读取')
    await wrapper.get('[aria-label="刷新作业列表"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('还没有作业')
    wrapper.unmount()
  })

  it('keeps assignments accessible when practice fails and lets the student retry separately', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce({ pending: [task('pending')], correction_required: [], completed: [] })
      .mockRejectedValueOnce(new Error('private details'))
      .mockResolvedValueOnce({ items: [] })
    vi.stubGlobal('$fetch', request)
    const wrapper = mount(StudentHome, options)
    await flushPromises()
    expect(wrapper.get('[data-group="pending"] a').text()).toContain('进入作答')
    expect(wrapper.get('[aria-label="我的错题"]').text()).toContain('暂时无法读取错题')
    expect(wrapper.text()).not.toContain('private details')
    await wrapper.get('[aria-label="刷新错题"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="我的错题"]').exists()).toBe(false)
    expect(request.mock.calls.map(([url]) => url)).toEqual([
      '/api/core/v1/student/assignments', '/api/core/v1/student/practice', '/api/core/v1/student/practice'
    ])
    wrapper.unmount()
  })
})
