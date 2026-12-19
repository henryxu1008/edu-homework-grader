// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import StudentPractice from '../app/components/student/StudentPractice.vue'
import type { KnowledgeMastery, PracticeItem } from '../app/lib/student-api'

const item: PracticeItem = {
  assignment_id: 'source', item_id: 'q1', assignment_title: '加法', position: 2,
  subject: 'mathematics', question_type: 'M1', prompt: '2 + 3 = ?', reading_material: null,
  miss_count: 3, can_check: true, target: null
}

const record: KnowledgeMastery = {
  model_version: 'practice-mastery-v2', evidence_level: 'moderate',
  class_name: '甲班', subject: 'mathematics', knowledge_point: '加法', review_due: true,
  level: 'weak', mastery_percent: 36, attempt_count: 3, days_since_last: 2
}

async function practice(items: PracticeItem[], mastery: KnowledgeMastery[] = []) {
  const request = vi.fn().mockResolvedValueOnce({ items, mastery })
  vi.stubGlobal('$fetch', request)
  const wrapper = mount(StudentPractice, {
    global: {
      stubs: {
        NuxtLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
        MathAnswerField: true
      }
    }
  })
  await flushPromises()
  return { wrapper, request }
}

describe('student practice', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('links a due knowledge point to its assigned exercise and clears estimates when refresh fails', async () => {
    const { wrapper, request } = await practice([{
      ...item, knowledge_point: '加法', review_due: true, can_check: false,
      target: { kind: 'objective', assignment_id: 'next', assignment_title: '专项', position: 1, item_id: 'x/y' }
    }], [record])
    const card = wrapper.get('article')
    expect(card.text()).toContain('该复习了')
    expect(card.get('a').text()).toContain('练习同知识点')
    expect(card.get('a').attributes('href')).toBe('/student/assignments/next?item=x%2Fy')
    expect(wrapper.get('li').text()).toContain('优先巩固')
    expect(wrapper.get('li').text()).toContain('36%')
    expect(wrapper.get('li').text()).toContain('证据适中')
    expect(wrapper.get('details').text()).toContain('数学记录每过 45 天、英语记录每过 30 天')
    expect(wrapper.get('details').text()).toContain('试做不计入')
    request.mockRejectedValueOnce(new Error('Private error'))
    await wrapper.get('button[aria-label="刷新错题"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('li').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Private error')
    wrapper.unmount()
  })

  it('shows progress without mistakes, limits rows and protects estimates with few distinct questions', async () => {
    const { wrapper } = await practice([], [
      { ...record, attempt_count: 2 },
      { ...record, knowledge_point: '减法', level: 'insufficient', mastery_percent: null },
      { ...record, knowledge_point: '乘法', level: 'secure', evidence_level: 'strong', attempt_count: 12, mastery_percent: 92, review_due: false },
      { ...record, knowledge_point: '除法', level: 'developing', mastery_percent: 73 }
    ])
    expect(wrapper.find('article').exists()).toBe(false)
    const rows = wrapper.findAll('li')
    expect(rows).toHaveLength(3)
    for (const row of rows.slice(0, 2)) {
      expect(row.text()).toContain('证据有限')
      expect(row.text()).not.toContain('%')
      expect(row.text()).not.toContain('该复习了')
    }
    expect(rows[2].text()).toContain('92%')
    expect(rows[2].text()).toContain('证据较充分')
    await wrapper.get('button[aria-expanded="false"]').trigger('click')
    expect(wrapper.findAll('li')).toHaveLength(4)
    expect(wrapper.text()).toContain('73%')
    wrapper.unmount()
  })

  it('withholds percentages and review alerts for old records, limited evidence or unsupported models', async () => {
    const { wrapper } = await practice([], [
      { ...record, attempt_count: 7, evidence_level: 'limited', days_since_last: 130 },
      { ...record, attempt_count: 8, model_version: 'practice-mastery-v1' },
    ])
    for (const row of wrapper.findAll('li')) {
      expect(row.text()).not.toContain('%')
      expect(row.text()).not.toContain('该复习了')
      expect(row.text()).toContain('暂不估算')
    }
    wrapper.unmount()
  })

  it('links assigned variants and repeats to the exact item and offers review only for unsupported types', async () => {
    const target = { assignment_id: 'followup', assignment_title: '巩固练习', position: 5, item_id: 'f1' }
    const { wrapper } = await practice([
      { ...item, can_check: false, target: { ...target, kind: 'variant' } },
      { ...item, item_id: 'q2', miss_count: 2, can_check: false, target: { ...target, kind: 'repeat', item_id: 'f2' } },
      { ...item, item_id: 'q3', miss_count: 1, question_type: 'M2', can_check: false }
    ])
    const [variant, repeat, other] = wrapper.findAll('article')
    expect(variant.text()).toContain('优先练习')
    expect(variant.text()).toContain('错 3 次')
    expect(variant.text()).toContain('巩固练习')
    expect(variant.get('a').attributes('href')).toBe('/student/assignments/followup?item=f1')
    expect(repeat.text()).not.toContain('优先练习')
    expect(repeat.get('a').text()).toContain('练习同题')
    expect(repeat.get('a').attributes('href')).toBe('/student/assignments/followup?item=f2')
    expect(other.findAll('a')).toHaveLength(1)
    expect(other.get('a').attributes('href')).toBe('/student/assignments/source?item=q3')
    expect(wrapper.find('article button').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each(['E1', 'E4'])('keeps unsupported legacy %s questions available for review only', async (kind) => {
    const { wrapper } = await practice([{
      ...item, subject: 'english', question_type: kind, can_check: false
    }])
    const card = wrapper.get('article')
    expect(card.get('a').attributes('href')).toBe('/student/assignments/source?item=q1')
    expect(card.find('button').exists()).toBe(false)
    expect(card.find('form').exists()).toBe(false)
    wrapper.unmount()
  })

  it('checks only an explicit answer with the current CSRF token, allows retry and clears on collapse', async () => {
    const { wrapper, request } = await practice([item])
    await wrapper.get('article button').trigger('click')
    expect(wrapper.text()).toContain('不计入正式成绩')
    const field = wrapper.get('textarea')
    expect(field.attributes('maxlength')).toBe('500')
    expect(field.attributes('autocomplete')).toBe('off')
    for (const invalid of ['  ', 'x'.repeat(501)]) {
      await field.setValue(invalid)
      await wrapper.get('form').trigger('submit')
      expect(request).toHaveBeenCalledTimes(1)
    }
    request.mockResolvedValueOnce({ csrf_token: 'token' }).mockResolvedValueOnce({
      outcome: 'retry', score: 0, max_score: 1, requires_review: false
    })
    await field.setValue('4')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(request).toHaveBeenNthCalledWith(2, '/api/auth/session')
    expect(request).toHaveBeenNthCalledWith(3, '/api/core/v1/student/practice/q1/check', expect.objectContaining({
      method: 'POST', cache: 'no-store', headers: { 'X-CSRF-Token': 'token' }, body: { text: '4' }
    }))
    expect(wrapper.text()).toContain('再试一次')
    request.mockResolvedValueOnce({ csrf_token: 'token' }).mockResolvedValueOnce({
      outcome: 'correct', score: 1, max_score: 1, requires_review: false
    })
    await field.setValue('5')
    expect(wrapper.text()).not.toContain('再试一次')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('回答正确')
    await wrapper.get('article button').trigger('click')
    await wrapper.get('article button').trigger('click')
    expect(wrapper.get('textarea').element.value).toBe('')
    expect(wrapper.text()).not.toContain('回答正确')
    wrapper.unmount()
  })

  it('shows the passage and treats even a full E4 score as provisional', async () => {
    const { wrapper, request } = await practice([{
      ...item, subject: 'english', question_type: 'E4', reading_material: 'First line.\nSecond line.', prompt: 'Why?'
    }])
    await wrapper.get('article button').trigger('click')
    expect(wrapper.get('.material').text()).toBe('First line.\nSecond line.')
    request.mockResolvedValueOnce({ csrf_token: 'token' }).mockResolvedValueOnce({
      outcome: 'review', score: 2, max_score: 2, requires_review: true
    })
    await wrapper.get('textarea').setValue('Explanation.')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('暂得 2 / 2 分，仅供自查')
    expect(wrapper.text()).toContain('需教师复核')
    expect(wrapper.text()).not.toContain('回答正确')
    wrapper.unmount()
  })

  it('checks an eligible M2 with the existing MathJSON editor and no formal answer save', async () => {
    const { wrapper, request } = await practice([{ ...item, question_type: 'M2', can_check_math: true }])
    await wrapper.get('article button').trigger('click')
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
    const answer = { format: 'mathjson-v1', latex: 'x+1', mathjson: ['Add', 'x', 1] }
    wrapper.getComponent({ name: 'MathAnswerField' }).vm.$emit('update:modelValue', answer)
    request.mockResolvedValueOnce({ csrf_token: 'token' }).mockResolvedValueOnce({
      outcome: 'correct', score: 1, max_score: 1, requires_review: false
    })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(3)
    expect(request).toHaveBeenLastCalledWith('/api/core/v1/student/practice/q1/check', expect.objectContaining({
      method: 'POST', body: answer
    }))
    expect(wrapper.text()).toContain('回答正确')
    wrapper.unmount()
  })

  it('does not send text without a session, echo error details or transfer answers between questions', async () => {
    const { wrapper, request } = await practice([
      { ...item, subject: 'english', question_type: 'E1' }, { ...item, item_id: 'q2' }
    ])
    const [first, second] = wrapper.findAll('article')
    await first.get('button').trigger('click')
    request.mockResolvedValueOnce(null)
    await first.get('textarea').setValue('Private answer')
    await first.get('form').trigger('submit')
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(2)
    expect(first.text()).toContain('暂时无法检查')
    request.mockResolvedValueOnce({ csrf_token: 'token' }).mockRejectedValueOnce(new Error('Private error details'))
    await first.get('form').trigger('submit')
    await flushPromises()
    expect(first.text()).not.toContain('Private error details')
    await second.get('button').trigger('click')
    expect(first.find('textarea').exists()).toBe(false)
    expect(second.get('textarea').element.value).toBe('')
    wrapper.unmount()
  })
})
