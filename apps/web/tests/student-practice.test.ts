// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import StudentPractice from '../app/components/student/StudentPractice.vue'
import type { KnowledgeMastery, PracticeFollowUp, PracticeItem, PracticeNextStep } from '../app/lib/student-api'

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

const followUp: PracticeFollowUp = {
  version: 'practice-follow-up-v1', source: item, correction: null, new_question: null,
  retest: null, retest_in_days: null, target: null
}

const newQuestion = {
  assignment_id: 'new/a', assignment_title: '小练习', item_id: 'new&b', position: 3, full_score: true
}

const retest = {
  assignment_id: 'later', assignment_title: '两周后', item_id: 'later-1', position: 1,
  full_score: false, interval_days: 16
}

function step(action: PracticeNextStep['action'], reason: PracticeNextStep['reason'], focus: PracticeNextStep['focus']): PracticeNextStep {
  return { version: 'practice-next-step-v1', action, reason, focus }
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

  it('replaces the next action after submission and publication without retaining an old target', async () => {
    const ready = {
      ...followUp, new_question: newQuestion, retest_in_days: 0,
      target: { assignment_id: 'next/2', item_id: 'z?', position: 4, assignment_title: '周练' },
      next_step: step('take_retest', 'retest_due', 'new_question')
    }
    const { wrapper, request } = await practice([], [{ ...record, follow_up: ready }])
    const history = () => wrapper.get('.follow-up')
    expect(history().text()).toContain('首次满分公布已满 14 天')
    expect(history().get('.button').attributes('href')).toBe('/student/assignments/next%2F2?item=z%3F')
    const refresh = async (follow_up: PracticeFollowUp) => {
      request.mockResolvedValueOnce({ items: [], mastery: [{ ...record, follow_up }] })
      await wrapper.get('button[aria-label="刷新学习进度"]').trigger('click')
      await flushPromises()
    }
    await refresh({ ...ready, target: null, next_step: step('await_result', 'submitted', 'new_question') })
    expect(history().text()).toContain('复测待公布')
    expect(history().text()).not.toMatch(/已可复测|待做|去做|已完成/)
    expect(history().find('.button').exists()).toBe(false)
    const published = { ...followUp, new_question: newQuestion, retest: { ...retest, full_score: true, correction: 'miss' as const } }
    await refresh({ ...published, next_step: step('review_feedback', 'correction_miss', 'retest') })
    expect(history().text()).toContain('复测题最近一次订正仍未满分')
    expect(history().text()).not.toMatch(/已完成|已掌握|复测待公布/)
    expect(history().get('.button').attributes('href')).toBe('/student/assignments/later?item=later-1')
    await refresh({ ...published, next_step: { ...ready.next_step, version: 'unknown' } })
    expect(history().text()).toContain('最新订正未满分')
    expect(history().text()).not.toMatch(/下一步|已完成|已掌握/)
    expect(request).toHaveBeenCalledTimes(4)
    wrapper.unmount()
  })

  it('distinguishes review from retesting and preserves the authorized next question after a correction', async () => {
    const { wrapper } = await practice([], [
      { ...record, follow_up: { ...followUp, new_question: newQuestion, retest_in_days: 6, next_step: step('review', 'review_due', 'source') } },
      { ...record, follow_up: {
        ...followUp, new_question: { ...newQuestion, full_score: false, correction: 'full' },
        target: retest, next_step: step('try_new', 'correction_full', 'new_question')
      } },
      { ...record, review_due: false, follow_up: {
        ...followUp, new_question: newQuestion, retest: { ...retest, full_score: true },
        next_step: step('reflect', 'retest_full', 'retest')
      } }
    ])
    const [due, corrected, passed] = wrapper.findAll('.follow-up')
    expect(due.text()).toContain('6 天后可复测')
    expect(due.text()).toContain('知识点已到复习时间')
    expect(due.get('.button').attributes('href')).toBe('/student/assignments/source?item=q1')
    expect(corrected.text()).toContain('订正已满分，还需要用不同的新题检验')
    expect(corrected.get('.button').attributes('href')).toBe('/student/assignments/later?item=later-1')
    expect(passed.text()).toContain('这次间隔复测首次作答满分')
    expect(passed.text()).not.toMatch(/已掌握|已完成|去做新题/)
    wrapper.unmount()
  })

  it('shows published follow-up without exposing a limited estimate and links exact items', async () => {
    const { wrapper, request } = await practice([], [{
      ...record, model_version: 'practice-mastery-v3', evidence_level: 'limited', review_in_days: 0,
      follow_up: {
        ...followUp, correction: 'full', new_question: newQuestion, retest,
        target: { assignment_id: 'next/1', assignment_title: '周练', item_id: 'a?b', position: 5 }
      }
    }])
    const row = wrapper.get('li')
    expect(row.text()).toContain('暂不估算')
    expect(row.text()).not.toMatch(/%|该复习了|已掌握|迁移|无提示|独立/)
    expect(wrapper.get('details').text()).toContain('至少间隔 14 天')
    expect(wrapper.get('details').text()).toContain('首次打开')
    const history = row.get('[aria-label="错题跟进记录"]')
    expect(history.text()).toContain('订正满分')
    expect(history.text()).toContain('新题首次作答满分')
    expect(history.text()).toContain('间隔 16 天复测，首次作答未满分')
    expect(history.text()).toContain('回看复测题的反馈')
    expect(history.text()).toContain('去做新题《周练》第 5 题')
    expect(history.findAll('a').map(link => link.attributes('href'))).toEqual([
      '/student/assignments/source?item=q1',
      '/student/assignments/new%2Fa?item=new%26b',
      '/student/assignments/later?item=later-1',
      '/student/assignments/next%2F1?item=a%3Fb'
    ])
    expect(request).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('separates published corrections from new attempts and gives a next step after misses', async () => {
    const { wrapper } = await practice([], [
      { ...record, follow_up: followUp },
      { ...record, follow_up: { ...followUp, correction: 'miss' } },
      { ...record, follow_up: { ...followUp, correction: 'full', new_question: { ...newQuestion, full_score: false } } }
    ])
    const [source, correction, attempt] = wrapper.findAll('li')
    expect(source.text()).toContain('暂无已公布的订正')
    expect(source.text()).toContain('新题尚未验证')
    expect(correction.text()).toContain('订正未满分')
    expect(correction.text()).toContain('检查原题中出错的步骤')
    expect(attempt.text()).toContain('新题首次作答未满分')
    expect(attempt.text()).toContain('回看新题的反馈')
    for (const row of [source, correction, attempt]) {
      expect(row.text()).toContain('复测尚未验证')
      expect(row.text()).not.toMatch(/已可复测|天后可复测|去做新题/)
    }
    wrapper.unmount()
  })

  it('keeps the first result distinct from the latest correction and links to current feedback', async () => {
    const { wrapper } = await practice([], [
      { ...record, follow_up: { ...followUp, new_question: newQuestion, retest: { ...retest, correction: 'full' } } },
      { ...record, follow_up: { ...followUp, new_question: { ...newQuestion, full_score: false, correction: 'miss' } } }
    ])
    const [fixed, retry] = wrapper.findAll('.follow-up')
    expect(fixed.text()).toContain('复测，首次作答未满分 · 最新订正满分')
    expect(fixed.text()).toContain('可查看最近公布的反馈')
    expect(fixed.text()).toContain('不同的新题')
    expect(fixed.text()).not.toContain('找出错因')
    expect(retry.text()).toContain('新题首次作答未满分 · 最新订正未满分')
    expect(retry.text()).toContain('请先查看老师的反馈')
    wrapper.unmount()
  })

  it('keeps a retest countdown separate from review alerts and published retests', async () => {
    const previous = { ...followUp, new_question: newQuestion }
    const { wrapper } = await practice([], [
      { ...record, attempt_count: 2, follow_up: { ...previous, retest_in_days: 4 } },
      { ...record, review_due: false, follow_up: { ...previous, retest_in_days: 0 } },
      { ...record, follow_up: { ...previous, retest: { ...retest, full_score: true } } }
    ])
    const [soon, ready, published] = wrapper.findAll('li')
    expect(soon.text()).toContain('4 天后可复测')
    expect(soon.text()).toContain('请照常完成其他作业')
    expect(soon.text()).not.toMatch(/%|该复习了|已可复测|去做新题/)
    expect(ready.text()).toContain('已可复测')
    expect(ready.text()).toContain('如果已经提交，请等老师公布结果')
    expect(ready.text()).not.toMatch(/0 天后|该复习了|去做新题/)
    expect(published.text()).toContain('间隔 16 天复测，首次作答满分')
    expect(published.text()).toContain('本轮复测已完成')
    expect(published.text()).not.toMatch(/复测尚未验证|可复测|找出错因|已掌握/)
    wrapper.unmount()
  })

  it('labels a due retest using the authorized target without a prediction or extra request', async () => {
    const { wrapper, request } = await practice([], [{
      ...record, attempt_count: 2, follow_up: {
        ...followUp, new_question: newQuestion, retest_in_days: 0,
        target: { assignment_id: 'next/2', item_id: 'z?', position: 4, assignment_title: '周练' }
      }
    }])
    const history = wrapper.get('.follow-up')
    expect(history.get('.button').text()).toBe('去做复测题《周练》第 4 题')
    expect(history.get('.button').attributes('href')).toBe('/student/assignments/next%2F2?item=z%3F')
    expect(history.text()).not.toMatch(/等老师公布|%|预测|掌握/)
    expect(request).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('keeps a completed source available without marking it as a priority when no ranks remain', async () => {
    const { wrapper } = await practice([{ ...item, practice_rank: null, practice_reason: null }], [{
      ...record, follow_up: { ...followUp, new_question: newQuestion, retest: { ...retest, full_score: true } }
    }])
    expect(wrapper.text()).toContain('本轮复测已完成')
    expect(wrapper.get('article').text()).toContain('立即试做')
    expect(wrapper.text()).not.toMatch(/本轮推荐|推荐 1|再练一次|优先练习/)
    wrapper.unmount()
  })

  it('hides missing and unsupported follow-up records without changing v2 and v3 estimates', async () => {
    const { wrapper } = await practice([], [
      { ...record, follow_up: null },
      { ...record, model_version: 'practice-mastery-v3', follow_up: { ...followUp, version: 'future', target: newQuestion } }
    ])
    expect(wrapper.find('a').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('复测')
    for (const row of wrapper.findAll('li')) expect(row.text()).toContain('36%')
    wrapper.unmount()
  })

  it('explains v3 corrections and shows a review interval only for supported estimates', async () => {
    const v3 = { ...record, model_version: 'practice-mastery-v3', correction_count: 1, review_in_days: 0 }
    const { wrapper } = await practice([], [
      v3,
      { ...v3, knowledge_point: '减法', level: 'developing', mastery_percent: 69, review_due: false, review_in_days: 1 },
      { ...v3, knowledge_point: '乘法', evidence_level: 'limited', correction_count: 3 }
    ])
    expect(wrapper.get('details').text()).toContain('订正题只算首次作答的一半')
    const [due, soon, limited] = wrapper.findAll('li')
    expect(due.text()).toContain('其中 1 题为订正')
    expect(due.text()).toContain('36%')
    expect(due.text()).toContain('该复习了')
    expect(soon.text()).toContain('1 天后复习')
    expect(soon.text()).not.toContain('该复习了')
    expect(limited.text()).toContain('其中 3 题为订正')
    expect(limited.text()).toContain('暂不估算')
    expect(limited.text()).not.toMatch(/%|复习/)
    wrapper.unmount()
  })

  it('follows the round ranking, keeping review-only questions and the original order in the full list', async () => {
    const { wrapper, request } = await practice([
      { ...item, practice_rank: 3, practice_reason: 'repeated' },
      { ...item, item_id: 'q2', prompt: 'Review', can_check: false, practice_rank: null, practice_reason: null },
      { ...item, item_id: 'q3', prompt: 'Assigned', practice_rank: 1, practice_reason: 'due', review_due: true,
        can_check: false, target: { kind: 'variant', assignment_id: 'next', item_id: 'x', assignment_title: '课后', position: 1 } },
      { ...item, item_id: 'q4', prompt: 'Practice', practice_rank: 2, practice_reason: 'weak' },
    ])
    const prompts = () => wrapper.findAll('article h3').map(heading => heading.text())
    expect(prompts()).toEqual(['Assigned', 'Practice', item.prompt])
    const [assigned, weak, repeated] = wrapper.findAll('article')
    expect(assigned.text()).toContain('推荐 1 · 该复习了')
    expect(weak.text()).toContain('推荐 2 · 知识点需巩固')
    expect(repeated.text()).toContain('推荐 3 · 多次出错')
    expect(assigned.find('button').exists()).toBe(false)
    await assigned.get('a').trigger('click')
    expect(wrapper.get('[role=status]').text()).toContain('已试做 0 / 2 题')
    expect(wrapper.get('[role=status]').text()).toContain('1 题需在作业中提交')
    await wrapper.get('.round button').trigger('click')
    expect(prompts()).toEqual([item.prompt, 'Review', 'Assigned', 'Practice'])
    expect(wrapper.findAll('article')[1].find('button').exists()).toBe(false)
    await wrapper.get('.round button').trigger('click')
    expect(prompts()).toEqual(['Assigned', 'Practice', item.prompt])
    expect(request).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('counts each successfully checked question once, regardless of score, and resets on refresh', async () => {
    const items: PracticeItem[] = [{ ...item, practice_rank: 1, practice_reason: 'retry' }]
    const { wrapper, request } = await practice(items)
    expect(wrapper.get('article').text()).toContain('再练一次')
    await wrapper.get('article button').trigger('click')
    await wrapper.get('textarea').setValue('4')
    request.mockResolvedValueOnce({ csrf_token: 'token' }).mockRejectedValueOnce(new Error('offline'))
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('.round').text()).toContain('已试做 0 / 1 题')
    for (const outcome of ['retry', 'correct']) {
      request.mockResolvedValueOnce({ csrf_token: 'token' }).mockResolvedValueOnce({
        outcome, score: outcome === 'correct' ? 1 : 0, max_score: 1, requires_review: false
      })
      await wrapper.get('textarea').setValue(outcome === 'correct' ? '5' : '4')
      await wrapper.get('form').trigger('submit')
      await flushPromises()
      expect(wrapper.get('.round').text()).toContain('已试做 1 / 1 题')
    }
    await wrapper.get('article button').trigger('click')
    expect(wrapper.get('article').text()).toContain('已试做')
    request.mockResolvedValueOnce({ items })
    await wrapper.get('button[aria-label="刷新错题"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.round').text()).toContain('已试做 0 / 1 题')
    expect(wrapper.get('article').text()).not.toContain('已试做')
    wrapper.unmount()
  })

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
