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
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue({
      pending: [task('submitted_pending_review'), task('overdue'), task('pending')],
      correction_required: [task('correction_pending_review'), task('correction_required')],
      completed: [task('completed')]
    }))
    const wrapper = mount(StudentHome, options)
    await flushPromises()
    expect(wrapper.get('.list-heading').text()).toContain('还有 2 份')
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
    }))
    const wrapper = mount(StudentHome, options)
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('暂时无法读取')
    await wrapper.get('[aria-label="刷新作业列表"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('还没有作业')
    wrapper.unmount()
  })
})
