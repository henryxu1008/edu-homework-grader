// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TeacherReadingAssist from '../app/components/teacher/TeacherReadingAssist.vue'
import type { ReadingAssistance, ReadingContext, SemanticReadingPoint } from '../app/lib/teacher-api'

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

const passage = 'It began to rain. Lucy read a book.'
const answer = 'She read <em>a book</em> because of the rain.'
const point: SemanticReadingPoint = {
  ...analysis.points[0], reason: 'semantic_support', risks: [],
  semantic: {
    status: 'supported',
    checks: { actor: 'aligned', action: 'aligned', object: 'aligned', relation: 'aligned', quantity: 'irrelevant' },
    source_quotes: ['It began to rain.', 'Lucy read a book.'], answer_quote: answer,
    previous_risks: ['role', 'relation'],
  },
}
const revision: ReadingAssistance = { ...analysis, schema_version: 'reading-evidence-v3', points: [point] }

function subject() {
  const request = vi.fn().mockResolvedValueOnce({ csrf_token: 'token' })
  vi.stubGlobal('$fetch', request)
  const wrapper = mount(TeacherReadingAssist, { props: { taskId: 'task/one', version: 3, disabled: false, passage, answer } })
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

  it.each([false, true])('shows omitted context literally and never guesses a repeated citation (%s)', async repeated => {
    const { request, wrapper } = subject()
    const original = '☔ <em>Earlier</em> that morning.\n' + passage + (repeated ? ' Lucy read a book.' : '')
    await wrapper.setProps({ passage: original })
    request.mockResolvedValueOnce({
      ...revision, points: [{ ...point, semantic: { ...point.semantic, source_quotes: ['Lucy read a book.'] } }],
    })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.passage-text').element.textContent).toBe(original)
    expect(wrapper.find('em').exists()).toBe(false)
    expect(wrapper.findAll('mark').map(e => e.text())).toEqual(repeated ? [] : ['Lucy read a book.'])
    expect(wrapper.get('details').text().includes('无法唯一定位')).toBe(repeated)
    await wrapper.setProps({ version: 4 })
    expect(wrapper.find('details').exists()).toBe(false)
    wrapper.unmount()
  })

  it('presents cross-sentence excerpts separately from original risks and does not expose raw markup', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce(revision)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(2)
    expect(request.mock.calls[1][1].body).toEqual({ version: 3 })
    expect(wrapper.text()).toContain('本地语义复核')
    expect(wrapper.get('.previous').text()).toContain('动作角色、方向与因果')
    expect(wrapper.get('.previous').text()).toContain('本轮未保留')
    expect(wrapper.get('.excerpts').text()).toContain('完整作答')
    expect(wrapper.find('.full-passage').exists()).toBe(false)
    expect(wrapper.findAll('.citation-role').map(el => el.text())).toEqual(['关联原文', '含关键短语'])
    expect(wrapper.get('.checks').text()).toContain('主体、动作、对象、事实关系')
    expect(wrapper.get('.checks').text()).not.toContain('数量')
    expect(wrapper.findAll('.excerpt').map(e => e.text())).toEqual([...point.semantic.source_quotes, answer])
    expect(wrapper.find('em, .alert, input, textarea, select, button').exists()).toBe(false)
    expect(wrapper.text()).not.toMatch(/分|建议|正确|一致|符合|[0-9] *\//)
    expect(wrapper.text()).toContain('由您决定如何处理')
    await wrapper.setProps({ answer: 'A different response.' })
    expect(wrapper.text()).not.toContain('Lucy')
    wrapper.unmount()
  })

  it('keeps outstanding warnings prominent even with semantic support', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...revision, points: [{
      ...point, risks: ['role'], reason: 'needs_check', semantic: { ...point.semantic, answer_quote: 'She read' },
    }] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.previous').text()).toContain('动作角色、方向与因果')
    expect(wrapper.get('.previous').text()).not.toContain('本轮未保留')
    expect(wrapper.get('.excerpts').text()).toContain('作答摘录')
    expect(wrapper.findAll('.excerpt').at(-1)?.text()).toBe('She read')
    expect(wrapper.get('.alert').text()).toContain('当前提示')
    expect(wrapper.get('.alert').text()).toContain('核对动作的发出者和承受者')
    expect(wrapper.get('.alert').text()).not.toContain('因果')
    wrapper.unmount()
  })

  it('does not reintroduce a cleared warning when only the syntax fields are incomplete', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...revision, points: [{
      ...point, context: { ...context, subject: null, action: null },
    }] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.previous').text()).toContain('本轮未保留')
    expect(wrapper.find('.alert').exists()).toBe(false)
    wrapper.unmount()
  })

  it('flags a new semantic conflict even if the initial check had no warnings', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...revision, points: [{
      ...point, reason: 'needs_check', risks: ['context'],
      semantic: {
        ...point.semantic, status: 'contradicted', previous_risks: [],
        checks: { ...point.semantic.checks, actor: 'unknown', relation: 'conflict' },
      },
    }] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.previous').text()).toContain('无')
    expect(wrapper.get('.alert').text()).toContain('新增提示')
    expect(wrapper.get('.conflict').text()).toContain('事实关系')
    expect(wrapper.get('.unknown').text()).toContain('主体')
    expect(wrapper.get('.alert').text()).toContain('核对关系')
    expect(wrapper.text()).not.toMatch(/分|正确|一致|符合|建议/)
    wrapper.unmount()
  })

  it('does not manufacture a quote when evidence is unavailable', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...revision, points: [{
      ...point, reason: 'needs_check', risks: ['insufficient'],
      semantic: {
        ...point.semantic, status: 'insufficient', previous_risks: [], source_quotes: [], answer_quote: null,
        checks: { ...point.semantic.checks, actor: 'unknown' },
      },
    }] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.excerpt').exists()).toBe(false)
    expect(wrapper.get('.excerpts').text()).toContain('请查看全文')
    expect(wrapper.get('.excerpts').text()).toContain('请查看完整作答')
    expect(wrapper.get('.alert').text()).toContain('证据不足')
    wrapper.unmount()
  })

  it('shows a missing link even when the local model marked the dimensions aligned', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...revision, points: [{
      ...point, reason: 'needs_check', risks: ['role', 'relation', 'insufficient'],
      semantic: { ...point.semantic, status: 'insufficient' },
    }] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.semantic-hint').text()).toContain('片段之间的关系尚未核实')
    expect(wrapper.get('.alert').text()).toContain('证据不足')
    wrapper.unmount()
  })

  it('retains earlier warnings when a new unit conflict is found', async () => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...revision, points: [{
      ...point, reason: 'needs_check', risks: ['role', 'relation', 'quantity'],
    }] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('数量和单位')
    expect(wrapper.text()).toContain('动作角色')
    wrapper.unmount()
  })

  it.each([
    { status: 'other' }, { status: 'contradicted' }, { status: 'insufficient' },
    { checks: { actor: 'aligned' } }, { checks: { ...point.semantic.checks, relation: 'conflict' } },
    { checks: { ...point.semantic.checks, actor: 'unknown' } },
    { previous_risks: ['unknown'] }, { previous_risks: ['entity', 'entity'] },
    { previous_risks: ['source'] }, { answer_quote: 'made up' }, { answer_quote: null },
    { source_quotes: [] }, { source_quotes: ['It began to rain.'] },
    { source_quotes: ['Lucy read a book.', 'It began to rain.'] },
    { source_quotes: ['Lucy read a book.', 'read a book.'] }, { source_quotes: ['Unexpected text'] },
    { suggested_score: 1 }, { confidence: 0.99 },
  ])('rejects ungrounded or invalid semantic evidence %o', async changes => {
    const { request, wrapper } = subject()
    request.mockResolvedValueOnce({ ...revision, points: [{
      ...point, semantic: { ...point.semantic, ...changes },
    }] })
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toContain('人工复核')
    expect(wrapper.text()).not.toContain('Lucy')
    wrapper.unmount()
  })

  it.each([
    { schema_version: 'reading-evidence-v1' },
    { schema_version: 'reading-evidence-v3' },
    { points: [point] },
    { ...revision, points: [point, point] },
    { ...revision, points: [{ ...point, reason: 'needs_check', risks: ['quantity'] }] },
    { ...revision, points: [{
      ...point, reason: 'needs_check', risks: ['quantity', 'role'],
      semantic: { ...point.semantic, previous_risks: ['quantity'] },
    }] },
    { ...revision, points: [{ ...point, context: { ...context, source: 'A made-up passage.' } }] },
    { ...revision, points: [{ ...point, risks: ['role'] }] },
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
