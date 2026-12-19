// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TeacherReadingAssist from '../app/components/teacher/TeacherReadingAssist.vue'
import type { ReadingAssistance, ReadingContext } from '../app/lib/teacher-api'

const context: ReadingContext = {
  focus: 'detail', source: 'Lucy read a book.', anchor: 'read a book',
  subject: 'Lucy', action: 'read', object: 'a book', time: null, condition: null, cause: null,
}
const analysis: ReadingAssistance = {
  schema_version: 'reading-evidence-v2',
  task_id: 'task/one', version: 3, model: 'cross-encoder/nli-deberta-v3-small',
  requires_review: true,
  points: [{ context, code: 'a', subject: 'Lucy', evidence: 'Lucy read a book.', reason: 'phrase', risks: [] }],
}

function subject() {
  const request = vi.fn().mockResolvedValueOnce({ csrf_token: 'token' })
  vi.stubGlobal('$fetch', request)
  const wrapper = mount(TeacherReadingAssist, { props: { taskId: 'task/one', version: 3, disabled: false } })
  return { request, wrapper }
}

describe('teacher reading assistance', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('only requests reading evidence on demand with the current version and CSRF token', async () => {
    const { request, wrapper } = subject()
    expect(request).not.toHaveBeenCalled()
    request.mockResolvedValueOnce(analysis)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(2)
    expect(request).toHaveBeenNthCalledWith(1, '/api/auth/session')
    expect(request).toHaveBeenNthCalledWith(2, '/api/core/v1/review-tasks/task%2Fone/reading-assistance', {
      method: 'POST', cache: 'no-store', retry: 0, signal: expect.any(AbortSignal),
      headers: { 'X-CSRF-Token': 'token' }, body: { version: 3 },
    })
    expect(wrapper.text()).toContain('原文短语出现在作答中')
    expect(wrapper.text()).toContain('即使没有风险提示，也请对照题干和原文')
    expect(wrapper.text()).toContain('时间条件和事实归属')
    expect(wrapper.text()).not.toMatch(/分|建议|正确|一致|符合|[0-9] *\//)
    expect(wrapper.get('.quote').text()).toContain('Lucy read a book.')
    expect(wrapper.get('.anchor').text()).toContain('read a book')
    expect(wrapper.get('.focus').text()).toContain('找出具体细节')
    expect(wrapper.findAll('dt').map(el => el.text())).toEqual(['主体', '动作', '对象'])
    expect(wrapper.findAll('dd').map(el => el.text())).toEqual(['Lucy', 'read', 'a book'])
    expect(wrapper.find('input,textarea,select,button').exists()).toBe(false)
    await wrapper.setProps({ version: 4 })
    expect(wrapper.text()).not.toContain('Lucy')
    wrapper.unmount()
  })

  it('shows the risks and never copies a hidden score from a legacy response', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({
      ...analysis, suggested_score: 1, max_score: 1,
      points: [{ ...analysis.points[0], score: 1, max_score: 1, risks: ['quantity', 'unknown'] }],
    })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toMatch(/分|建议|正确|一致|符合/)
    expect(wrapper.text()).toContain('核对数量和单位')
    expect(wrapper.text()).not.toContain('1 / 1')
    wrapper.unmount()
  })

  it.each([
    ['supported_entailment', '模型找到相近表达'],
    ['supported_paraphrase', '找到相近表达'],
    ['cause_phrase', '请核对因果关系'],
    ['alternative', '请核对具体含义'],
    ['needs_check', '请对照原文核实'],
    ['unknown', '请对照原文核实'],
  ])('keeps %s neutral even without a flagged risk', async (reason, hint) => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...analysis, points: [{ ...analysis.points[0], reason }] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain(hint)
    expect(wrapper.text()).toContain('即使没有风险提示')
    expect(wrapper.text()).not.toMatch(/分|建议|正确|一致|符合|[0-9] *\//)
    wrapper.unmount()
  })

  it('separates question focus, source, conditions and risks without rendering untrusted markup', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({
      ...analysis,
      points: [{ ...analysis.points[0], risks: ['context', 'role'], context: {
        ...context, focus: 'cause', source: 'Lucy read <em>a book</em> after school because it rained.',
        time: 'after school', condition: 'if it rained', cause: 'because it rained',
      } }],
    })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.focus').text()).toContain('解释原因')
    expect(wrapper.get('.quote').text()).toContain('Lucy read <em>a book</em>')
    expect(wrapper.find('em').exists()).toBe(false)
    expect(wrapper.findAll('dd').slice(-3).map(el => el.text())).toEqual(['after school', 'if it rained', 'because it rained'])
    expect(wrapper.get('.alert').text()).toContain('结合题干核对关系、时序和条件')
    expect(wrapper.get('.alert').text()).toContain('核对动作的发出者和承受者')
    expect(wrapper.find('.reason').exists()).toBe(false)
    wrapper.unmount()
  })

  it('flags a missing passage instead of presenting a rubric phrase as located source text', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({
      ...analysis,
      points: [{ ...analysis.points[0], context: { ...context, source: null, anchor: null } }],
    })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.alert').text()).toContain('无法定位原文句子')
    expect(wrapper.get('.anchor').text()).toContain('Lucy read a book.')
    expect(wrapper.find('.quote,dl,.reason').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each([
    { schema_version: 'reading-evidence-v1' },
    { points: [{ ...analysis.points[0], context: null }] },
    { points: [{ ...analysis.points[0], context: { ...context, focus: 'other' } }] },
    { points: [{ ...analysis.points[0], context: { ...context, action: undefined } }] },
  ])('requires a supported schema and all context keys for evidence', async malformed => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...analysis, ...malformed })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('人工复核')
    expect(wrapper.text()).not.toContain('Lucy')
    expect(wrapper.get('button').text()).toContain('重试分析')
    wrapper.unmount()
  })

  it.each([{ version: 2 }, { task_id: 'other' }])('discards results for stale task data %o', async changed => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...analysis, ...changed })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('任务已更新')
    expect(wrapper.text()).not.toContain('Lucy')
    wrapper.unmount()
  })

  it('cancels in-flight analysis on navigation and ignores delayed responses', async () => {
    const { request, wrapper } = subject()
    let release!: (value: ReadingAssistance) => void
    request.mockReturnValueOnce(new Promise<ReadingAssistance>(resolve => { release = resolve }))
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('button').attributes('disabled')).toBeDefined()
    await wrapper.setProps({ taskId: 'other' })
    expect(request.mock.calls[1][1].signal.aborted).toBe(true)
    release(analysis)
    await flushPromises()
    expect(wrapper.text()).not.toContain('Lucy')
    expect(wrapper.get('button').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it.each([[409, '任务已更新'], [503, '人工复核']] as const)('allows manual handling on %i', async (statusCode, text) => {
    const { request, wrapper } = subject()
    request.mockRejectedValueOnce({ statusCode, message: 'Private details' })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain(text)
    expect(wrapper.text()).not.toContain('Private details')
    expect(wrapper.find('button').exists()).toBe(statusCode === 503)
    wrapper.unmount()
  })
})
