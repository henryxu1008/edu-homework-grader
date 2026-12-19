// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import NewBatch from '../app/pages/teacher/ai-questions/new.vue'
import { createAiGenerationJob } from '../app/lib/teacher-ai-generation'
import { canCreateVariant, parseVariantQuery, variantQuestion } from '../app/lib/teacher-ai-variant'

const assignment = '80000000-0000-4000-8000-000000000001'
const item = '80000000-0000-4000-8000-000000000002'
const source = { assignment_id: assignment, assignment_item_id: item }
const question = {
  assignment_item_id: item, position: 3, question_type: 'M2', question_version_id: 'old-version',
  prompt: '化简这个代数式', graded_count: 5, incorrect_count: 3,
}
const results = {
  assignment_id: assignment,
  items: [question, { ...question, assignment_item_id: 'another', prompt: '其他原题' }],
  students: [{ student_name: '学生甲', score: 7 }],
}
function objective(id: string, types: string[], subject = 'Mathematics', activity = 'scored_question', status = 'active') {
  return {
    id, code: id, subject,
    revision: { id, text: id, allowed_question_types: types, status, activity_type: activity,
      difficulty_min: 0.3, difficulty_max: 0.7 },
  }
}

function classroom(options: {
  query?: Record<string, unknown>
  results?: unknown
  objectives?: unknown[]
  create?: (body: unknown) => Promise<unknown>
} = {}) {
  const route = reactive({ query: options.query ?? { assignment, item } })
  const create = vi.fn(options.create ?? (async (_body: unknown) => ({ id: 'job-1' })))
  const request = vi.fn(async (url: string, init?: { body?: unknown }) => {
    if (url.endsWith('/results')) return options.results ?? results
    if (url.endsWith('/curriculum-profiles')) return { items: [{ code: 'cn', name: '课程标准' }] }
    if (url.endsWith('/limits')) return { max_batch_size: 10, remaining_count: 3 }
    if (url.endsWith('/grade-mappings')) return { items: [{ internal_level: 'G7', external_label: '七年级' }] }
    if (url.includes('/objectives?')) return { items: options.objectives ?? [
      objective('matched', ['M1', 'M2']), objective('wrong-type', ['M1']),
      objective('wrong-subject', ['M2'], 'english'), objective('not-scored', ['M2'], 'mathematics', 'practice'),
      objective('retired', ['M2'], 'mathematics', 'scored_question', 'retired'),
    ] }
    if (url.endsWith('/session')) return { csrf_token: 'csrf' }
    if (url.endsWith('/jobs')) return create(init?.body)
    throw new Error('unexpected request')
  })
  vi.stubGlobal('useRoute', () => route)
  vi.stubGlobal('useHead', vi.fn())
  vi.stubGlobal('navigateTo', vi.fn())
  vi.stubGlobal('$fetch', request)
  vi.stubGlobal('crypto', { randomUUID: () => 'intent' })
  const wrapper = mount(NewBatch, {
    global: { stubs: {
      NuxtLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
      TeacherWorkbenchNav: true, LogoutButton: true, AppBrand: true,
    } },
  })
  return { wrapper, request, create, route }
}

async function selectGrade(wrapper: ReturnType<typeof classroom>['wrapper']) {
  await flushPromises()
  await wrapper.get('[aria-label="课程方案"]').setValue('cn')
  await flushPromises()
  await wrapper.get('[aria-label="年级"]').setValue('G7')
  await flushPromises()
}

afterEach(() => { vi.unstubAllGlobals() })

describe('teacher question variants', () => {
  it('offers variants only for reviewed mistakes in supported types', () => {
    for (const type of ['M1', 'M2', 'E1', 'E4']) expect(canCreateVariant({ ...question, question_type: type })).toBe(true)
    for (const type of ['E2', 'E3', 'other']) expect(canCreateVariant({ ...question, question_type: type })).toBe(false)
    expect(canCreateVariant({ ...question, graded_count: 0 })).toBe(false)
    expect(canCreateVariant({ ...question, incorrect_count: 0 })).toBe(false)
    expect(variantQuestion({ ...results, students: [], assignment_id: 'different' }, source)).toBeNull()
    expect(parseVariantQuery({})).toBeNull()
  })

  it('fails closed for incomplete, invalid and repeated source parameters', async () => {
    for (const query of [{ assignment }, { item }, { assignment, item: [item, item] }, { assignment: '../wrong', item }]) {
      const { wrapper, request } = classroom({ query })
      await flushPromises()
      expect(wrapper.get('[role=alert]').text()).toContain('原题链接')
      expect(wrapper.find('form').exists()).toBe(false)
      expect(request).not.toHaveBeenCalled()
      wrapper.unmount()
    }
  })

  it('never falls back to a general batch for changed results or revoked access', async () => {
    for (const value of [ { ...results, items: [] }, { ...results, items: [{ ...question, incorrect_count: 0 }] } ]) {
      const { wrapper, request } = classroom({ results: value })
      await flushPromises()
      expect(wrapper.get('[role=alert]').text()).toContain('不符合变式条件')
      expect(wrapper.find('form').exists()).toBe(false)
      expect(request).toHaveBeenCalledTimes(1)
    }
    const { wrapper } = classroom({ results: Promise.reject({ status: 404, data: 'private detail' }) })
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toContain('权限')
    expect(wrapper.text()).not.toContain('private detail')
    expect(wrapper.find('form').exists()).toBe(false)
  })

  it('displays only the selected question, filters objectives, defaults to one standard item and posts IDs', async () => {
    const { wrapper, create } = classroom()
    await selectGrade(wrapper)
    expect(wrapper.get('[aria-label="返回班级成绩"]').attributes('href')).toBe('/teacher/results/' + assignment + '#item-' + item)
    expect(wrapper.get('[aria-label="来源原题"]').text()).toContain(question.prompt)
    expect(wrapper.text()).not.toContain('其他原题')
    expect(wrapper.text()).not.toContain('学生甲')
    expect(wrapper.get('[aria-label="学科"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[aria-label="课程目标"]').findAll('option').map(node => node.attributes('value')))
      .toEqual(['', 'matched'])
    await wrapper.get('[aria-label="课程目标"]').setValue('matched')
    expect(wrapper.find('button[data-testid="question-type-M1-standard-increment"]').exists()).toBe(false)
    expect(wrapper.get('[aria-label="M2 标准 难度题数量"]').text()).toBe('1')
    expect(wrapper.get('textarea').attributes('maxlength')).toBe('500')
    await wrapper.get('[data-testid="question-type-M2-stretch-increment"]').trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(create).toHaveBeenCalledWith({
      curriculum_objective_revision_id: 'matched',
      items: [
        { question_type: 'M2', difficulty_band: 'standard' },
        { question_type: 'M2', difficulty_band: 'stretch' },
      ],
      requested_count: 2,
      variant_source: source,
    })
    expect(navigateTo).toHaveBeenCalledWith('/teacher/ai-questions?job=job-1')
  })

  it('does not pass untrusted source fields to the server', async () => {
    const request = vi.fn()
    const variant_source = { ...source, prompt: 'other question', students: results.students }
    await createAiGenerationJob(request, 'csrf', 'key', {
      curriculum_objective_revision_id: 'id', requested_count: 1,
      items: [{ question_type: 'M2', difficulty_band: 'standard' }], variant_source,
    })
    expect(request.mock.calls[0][1].body.variant_source).toEqual(source)
  })

  it('disables submission when no target matches the subject and type', async () => {
    const { wrapper, create } = classroom({ objectives: [objective('other', ['M1'])] })
    await selectGrade(wrapper)
    expect(wrapper.get('[role=alert]').text()).toContain('暂无适用于 M2 的课程目标')
    expect(wrapper.get('[data-testid="create-ai-generation-job"]').attributes('disabled')).toBeDefined()
    await wrapper.get('form').trigger('submit')
    expect(create).not.toHaveBeenCalled()
  })

  it.each([
    ['variant_source_not_found', '没有查看权限'],
    ['variant_source_not_eligible', '未满分'],
    ['variant_source_unsafe', '不适合发送'],
    ['variant_source_incompatible', '不兼容'],
  ])('blocks a rejected request and translates %s', async (code, message) => {
    const { wrapper, create } = classroom({
      create: async () => { throw { data: { detail: { code, private: 'hidden' } }, status: 422 } },
    })
    await selectGrade(wrapper)
    await wrapper.get('[aria-label="课程目标"]').setValue('matched')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toContain(message)
    expect(wrapper.text()).not.toContain('hidden')
    if (code === 'variant_source_incompatible') {
      expect(wrapper.get('[data-testid="create-ai-generation-job"]').attributes('disabled')).toBeDefined()
    } else {
      expect(wrapper.find('form').exists()).toBe(false)
    }
    expect(create).toHaveBeenCalledTimes(1)
  })

  it('discards a stale source response after a route change', async () => {
    let resolve!: (value: unknown) => void
    const pending = new Promise(done => { resolve = done })
    const { wrapper, route } = classroom({ results: pending })
    route.query = { assignment }
    await flushPromises()
    resolve(results)
    await flushPromises()
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.get('[role=alert]').text()).toContain('原题链接')
  })
})
