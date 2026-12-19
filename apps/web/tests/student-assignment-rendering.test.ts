// @vitest-environment happy-dom

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import AssignmentPage from '../app/pages/student/assignments/[assignmentId].vue'
import '../app/assets/css/main.css'
import { draftDatabase, resetDraftDatabase } from '../app/lib/drafts'

function assignmentDetail(readingMaterial: string | null) {
  return {
    id: 'assignment-1',
    title: 'English reading',
    status: 'pending',
    attempt: { id: 'attempt-1' },
    items: [
      {
        id: 'item-1',
        position: 1,
        prompt: 'Why did the students arrive late?',
        reading_material: readingMaterial,
        input: { kind: 'text-v1' },
        answer: null,
        version: 1
      }
    ]
  }
}

let requestedUrls: string[] = []

async function mountAssignmentPage(
  readingMaterial: string | null,
  saveFailure?: unknown | unknown[],
  sessionFailure?: unknown | unknown[],
  detail: Record<string, unknown> = {}
): Promise<VueWrapper> {
  const saveFailures = Array.isArray(saveFailure) ? [...saveFailure] : [saveFailure]
  const sessionFailures = Array.isArray(sessionFailure) ? [...sessionFailure] : [sessionFailure]
  vi.stubGlobal('$fetch', vi.fn(async (url: string) => {
    requestedUrls.push(url)
    if (url === '/api/auth/session') {
      const failure = sessionFailures.shift()
      if (failure) throw failure
      return { id: 'student-1', tenant_id: 'tenant-1', csrf_token: 'csrf-token' }
    }
    if (url.startsWith('/api/core/v1/student/attempts/')) {
      const failure = saveFailures.shift()
      if (failure) throw failure
      return { version: 2 }
    }
    return { ...assignmentDetail(readingMaterial), ...detail }
  }))
  const wrapper = mount(AssignmentPage, {
    attachTo: document.body,
    global: {
      stubs: {
        AppBrand: true,
        LogoutButton: true,
        MathAnswerField: true,
        NuxtLink: { template: '<a><slot /></a>' }
      }
    }
  })
  await flushPromises()
  return wrapper
}

describe('student assignment question rendering', () => {
  beforeEach(() => {
    requestedUrls = []
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('onBeforeUnmount', onBeforeUnmount)
    vi.stubGlobal('navigator', { onLine: true })
    vi.stubGlobal('onMounted', onMounted)
    vi.stubGlobal('navigateTo', vi.fn())
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('useRoute', () => ({ params: { assignmentId: 'assignment-1' } }))
    vi.stubGlobal('watch', watch)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  afterEach(async () => {
    await resetDraftDatabase()
  })

  it('opens the requested item with its saved answer and saves to that item only', async () => {
    vi.stubGlobal('useRoute', () => ({ params: { assignmentId: 'assignment-1' }, query: { item: 'item-2' } }))
    const first = assignmentDetail(null).items[0]
    const wrapper = await mountAssignmentPage(null, undefined, undefined, {
      items: [first, { ...first, id: 'item-2', position: 2, prompt: 'Second', answer: { format: 'text-v1', text: 'Saved' } }]
    })
    expect(wrapper.get('h2').text()).toBe('Second')
    const input = wrapper.get<HTMLTextAreaElement>('textarea[aria-label="答案"]')
    expect(input.element.value).toBe('Saved')
    await input.setValue('Revised')
    await vi.waitFor(() => expect(wrapper.text()).toContain('已同步。'))
    expect(requestedUrls.filter(url => url.includes('/answers/'))).toEqual(['/api/core/v1/student/attempts/attempt-1/answers/item-2'])
    wrapper.unmount()
  })

  it('prioritises a pending draft conflict over a practice link to another question', async () => {
    vi.stubGlobal('useRoute', () => ({ params: { assignmentId: 'assignment-1' }, query: { item: 'item-2' } }))
    await draftDatabase.drafts.put({
      tenantId: 'tenant-1', userId: 'student-1', attemptId: 'attempt-1', itemId: 'item-1',
      status: 'conflict', version: 1, updatedAt: 1, answer: { format: 'text-v1', text: 'Local draft' },
      serverVersion: 2, serverAnswer: { format: 'text-v1', text: 'Server' }
    })
    const first = assignmentDetail(null).items[0]
    const wrapper = await mountAssignmentPage(null, undefined, undefined, {
      items: [first, { ...first, id: 'item-2', position: 2, prompt: 'Second' }]
    })
    await vi.waitFor(() => expect(wrapper.find('[data-testid="keep-local-answer"]').exists()).toBe(true))
    expect(wrapper.get('h2').text()).toBe(first.prompt)
    expect(wrapper.get<HTMLTextAreaElement>('textarea[aria-label="答案"]').element.value).toBe('Local draft')
    expect(requestedUrls.some(url => url.includes('/answers/'))).toBe(false)
    wrapper.unmount()
  })

  it('renders multiline reading material before the question prompt', async () => {
    const wrapper = await mountAssignmentPage('First line.\nSecond line.')
    const material = wrapper.get('.reading-material')
    const prompt = wrapper.get('h2')

    expect(material.text()).toBe('First line.\nSecond line.')
    expect(
      material.element.compareDocumentPosition(prompt.element)
      & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy()
    expect(getComputedStyle(material.element).whiteSpace).toBe('pre-wrap')

    wrapper.unmount()
  })

  it('does not render a reading material block for legacy null material', async () => {
    const wrapper = await mountAssignmentPage(null)

    expect(wrapper.find('.reading-material').exists()).toBe(false)
    expect(wrapper.get('h2').text()).toBe('Why did the students arrive late?')

    wrapper.unmount()
  })

  it('shows item scores and accepts an appeal when full marks have no written feedback', async () => {
    const wrapper = await mountAssignmentPage(null, undefined, undefined, {
      status: 'completed',
      attempt: { id: 'attempt-1', attempt_number: 1, status: 'submitted' },
      grading: [{ assignment_item_id: 'item-1', score: 1, max_score: 1, feedback: [] }]
    })
    expect(wrapper.get('[aria-label="已发布反馈"]').text()).toContain('1 / 1 分')
    expect(wrapper.text()).not.toContain('未保存')
    expect(wrapper.find('textarea[aria-label="答案"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[aria-label="申诉理由"]').setValue('请核对第 1 题。')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(requestedUrls).toContain('/api/core/v1/student/attempts/attempt-1/appeals')
    expect(wrapper.text()).toContain('申诉已提交')
    wrapper.unmount()
  })

  it('keeps published feedback attached to the correct question, including a zero score', async () => {
    const item = assignmentDetail(null).items[0]
    const wrapper = await mountAssignmentPage(null, undefined, undefined, {
      status: 'completed',
      attempt: { id: 'attempt-2', attempt_number: 2, status: 'submitted' },
      items: [item, { ...item, id: 'item-2', position: 2, prompt: 'Second question' }],
      grading: [
        { assignment_item_id: 'item-2', score: 0, max_score: 2, feedback: [{ message: '请再看第 2 段。' }] },
        { assignment_item_id: 'item-1', score: 1, max_score: 1, feedback: [] }
      ],
      has_open_appeal: true
    })
    expect(wrapper.get('.grade-heading').text()).toContain('订正成绩1 / 3 分')
    expect(wrapper.text()).not.toContain('请再看第 2 段。')
    expect(wrapper.find('[aria-label="申诉理由"]').exists()).toBe(false)
    await wrapper.findAll('.item-links button')[1].trigger('click')
    expect(wrapper.get('.item-heading').text()).toContain('0 / 2 分')
    expect(wrapper.text()).toContain('请再看第 2 段。')
    wrapper.unmount()
  })

  it.each([
    ['submitted_pending_review', 1, '同步状态：已提交'],
    ['correction_pending_review', 2, '同步状态：订正已提交']
  ])('opens %s read-only, with no stale draft or pending save message', async (status, attemptNumber, label) => {
    const wrapper = await mountAssignmentPage(null, undefined, undefined, {
      status, attempt: { id: 'attempt-1', attempt_number: attemptNumber, status: 'submitted' }
    })
    expect(wrapper.text()).toContain(label)
    expect(wrapper.text()).not.toContain('未保存')
    expect(wrapper.text()).not.toContain('作答中')
    expect(wrapper.get('textarea[aria-label="答案"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[aria-label="申诉理由"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('labels previous marks during correction without allowing an appeal on an unpublished attempt', async () => {
    const wrapper = await mountAssignmentPage(null, undefined, undefined, {
      status: 'correction_required',
      attempt: { id: 'attempt-2', attempt_number: 2, status: 'draft' },
      grading: [{ assignment_item_id: 'item-1', score: 0, max_score: 1, feedback: [] }]
    })
    expect(wrapper.get('.grade-heading').text()).toContain('上次成绩')
    expect(wrapper.get('textarea[aria-label="答案"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).toContain('提交订正')
    expect(wrapper.find('[aria-label="申诉理由"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows a safe validation message and keeps the answer editable', async () => {
    const wrapper = await mountAssignmentPage(null, {
      statusCode: 422,
      data: { detail: { code: 'mathjson_invalid', message: 'internal parser secret' } }
    })

    const input = wrapper.get('textarea[aria-label="答案"]')
    expect(input.attributes('disabled')).toBeUndefined()
    ;(input.element as HTMLTextAreaElement).value = 'synthetic answer'
    await (wrapper.vm.$ as { setupState: { saveDraft: (event: Event) => Promise<void> } }).setupState.saveDraft({ target: input.element } as Event)
    await flushPromises()

    expect(requestedUrls).toContain('/api/core/v1/student/attempts/attempt-1/answers/item-1')
    expect(wrapper.text()).toContain('答案格式需要修改后再同步。')
    expect(wrapper.get('textarea[aria-label="答案"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).not.toContain('secret')
    wrapper.unmount()
  })

  it('blocks additional writes after a processing restriction', async () => {
    const wrapper = await mountAssignmentPage(null, { statusCode: 403 })

    const input = wrapper.get('textarea[aria-label="答案"]')
    expect(input.attributes('disabled')).toBeUndefined()
    ;(input.element as HTMLTextAreaElement).value = 'synthetic answer'
    await (wrapper.vm.$ as { setupState: { saveDraft: (event: Event) => Promise<void> } }).setupState.saveDraft({ target: input.element } as Event)
    await flushPromises()

    expect(requestedUrls).toContain('/api/core/v1/student/attempts/attempt-1/answers/item-1')
    expect(wrapper.text()).toContain('当前无法处理作答，请联系教师或管理员。')
    expect(wrapper.get('textarea[aria-label="答案"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('requires an explicit choice when the server has a newer answer', async () => {
    const wrapper = await mountAssignmentPage(null, {
      statusCode: 409,
      data: { current: { answer: { format: 'text-v1', text: 'server answer' }, version: 2 } }
    })
    const input = wrapper.get('textarea[aria-label="答案"]')
    ;(input.element as HTMLTextAreaElement).value = 'local answer'
    await (wrapper.vm.$ as { setupState: { saveDraft: (event: Event) => Promise<void> } }).setupState.saveDraft({ target: input.element } as Event)
    await flushPromises()

    expect(wrapper.get('[data-testid="use-server-answer"]').text()).toBe('采用服务器答案')
    expect(wrapper.get('[data-testid="keep-local-answer"]').text()).toBe('保留我的答案')
    expect(wrapper.text()).not.toContain('server answer')
    wrapper.unmount()
  })

  it('refreshes the BFF session once before retrying a 401 save', async () => {
    const wrapper = await mountAssignmentPage(null, [{ statusCode: 401 }, undefined])
    const input = wrapper.get('textarea[aria-label="答案"]')
    ;(input.element as HTMLTextAreaElement).value = 'synthetic answer'
    await (wrapper.vm.$ as { setupState: { saveDraft: (event: Event) => Promise<void> } }).setupState.saveDraft({ target: input.element } as Event)
    await flushPromises()

    expect(requestedUrls.filter((url) => url === '/api/auth/session')).toHaveLength(2)
    expect(requestedUrls.filter((url) => url.startsWith('/api/core/v1/student/attempts/'))).toHaveLength(2)
    expect(wrapper.text()).toContain('已同步。')
    wrapper.unmount()
  })

  it('redirects to the existing login route after a renewed session cannot save', async () => {
    const wrapper = await mountAssignmentPage(null, [{ statusCode: 401 }, { statusCode: 401 }])
    const input = wrapper.get('textarea[aria-label="答案"]')
    ;(input.element as HTMLTextAreaElement).value = 'synthetic answer'
    await (wrapper.vm.$ as { setupState: { saveDraft: (event: Event) => Promise<void> } }).setupState.saveDraft({ target: input.element } as Event)
    await flushPromises()

    expect(vi.mocked(navigateTo)).toHaveBeenCalledWith(
      '/api/auth/login?returnTo=%2Fstudent%2Fassignments%2Fassignment-1',
      { external: true }
    )
    expect(wrapper.text()).toContain('登录会话已过期，请重新登录。')
    expect(wrapper.get('textarea[aria-label="答案"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('retries one rate-limited save using Retry-After without a tight loop', async () => {
    const wrapper = await mountAssignmentPage(null, [
      { response: { status: 429, headers: { get: () => '0' } } },
      undefined
    ])
    const input = wrapper.get('textarea[aria-label="答案"]')
    ;(input.element as HTMLTextAreaElement).value = 'synthetic answer'
    await (wrapper.vm.$ as { setupState: { saveDraft: (event: Event) => Promise<void> } }).setupState.saveDraft({ target: input.element } as Event)
    await new Promise((resolve) => setTimeout(resolve, 0))
    await new Promise((resolve) => setTimeout(resolve, 0))
    await flushPromises()

    expect(requestedUrls.filter((url) => url.startsWith('/api/core/v1/student/attempts/'))).toHaveLength(2)
    wrapper.unmount()
  })

  it('removes named browser listeners when the assignment page unmounts', async () => {
    const removeEventListener = vi.spyOn(window, 'removeEventListener')
    const abort = vi.fn()
    vi.stubGlobal('AbortController', class {
      signal = {} as AbortSignal
      abort = abort
    })
    const wrapper = await mountAssignmentPage(null)

    wrapper.unmount()

    expect(removeEventListener).toHaveBeenCalledWith('online', expect.any(Function))
    expect(removeEventListener).toHaveBeenCalledWith('offline', expect.any(Function))
    expect(removeEventListener).toHaveBeenCalledWith('visibilitychange', expect.any(Function))
    expect(abort).toHaveBeenCalledTimes(1)
  })
})
