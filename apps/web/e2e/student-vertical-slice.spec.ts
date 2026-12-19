import { expect, test, type APIRequestContext, type APIResponse, type Page } from '@playwright/test'

const apiBaseUrl = 'http://127.0.0.1:18000'
const webBaseUrl = 'http://127.0.0.1:13000'
const STUDENT_TOKEN = 'e2e-student-token'
const TEACHER_TOKEN = 'e2e-teacher-token'

const studentHeaders = { Authorization: `Bearer ${STUDENT_TOKEN}` }

type AssignmentDetail = {
  grading?: Array<{ score: number; max_score: number; feedback: unknown[] }>
  attempt: { id: string }
  items: Array<{ id: string; question_version_id: string; answer?: Record<string, unknown> | null }>
}

async function expectOk(response: APIResponse, operation: string): Promise<void> {
  if (!response.ok()) {
    throw new Error(`${operation} failed with ${response.status()}: ${await response.text()}`)
  }
}

async function establishStudentSession(page: import('@playwright/test').Page): Promise<void> {
  const response = await page.request.post(`${webBaseUrl}/api/auth/e2e-session`, {
    headers: { 'X-E2E-Token': STUDENT_TOKEN },
  })
  await expectOk(response, 'create isolated E2E web session')
}

async function establishTeacherSession(page: import('@playwright/test').Page): Promise<void> {
  const response = await page.request.post(`${webBaseUrl}/api/auth/e2e-session`, {
    headers: { 'X-E2E-Token': TEACHER_TOKEN },
  })
  await expectOk(response, 'create isolated teacher E2E web session')
}

async function assignmentDetail(
  request: APIRequestContext,
  assignmentId: string,
): Promise<AssignmentDetail> {
  const response = await request.get(`${apiBaseUrl}/v1/student/assignments/${assignmentId}`, {
    headers: studentHeaders,
  })
  await expectOk(response, 'read student assignment')
  return response.json()
}

test('student keeps text and math drafts with their own questions after switching and refreshing', async ({
  page,
  request,
}) => {
  await establishStudentSession(page)
  await page.goto(`${webBaseUrl}/student`)

  const multiQuestionAssignment = page.locator('article', {
    has: page.getByRole('heading', { name: 'Draft isolation' }),
  })
  await multiQuestionAssignment.getByRole('link', { name: '进入作答' }).click()
  const mathField = page.getByLabel('数学答案')
  await expect(mathField).toBeVisible({ timeout: 15_000 })
  await mathField.fill('x+1')
  await expect(page.getByText('同步状态：已同步')).toBeVisible()

  await page.getByRole('button', { name: '下一题' }).click()
  const textField = page.getByLabel('答案')
  await expect(textField).toBeVisible()
  await textField.fill('A concise explanation.')
  await expect(page.getByText('同步状态：已同步')).toBeVisible()

  const assignmentId = new URL(page.url()).pathname.split('/').at(-1)!
  await expect.poll(async () => {
    const savedDetail = await assignmentDetail(request, assignmentId)
    return savedDetail.items[1].answer
  }).toEqual({
    format: 'text-v1',
    text: 'A concise explanation.',
  })

  await page.reload()
  await expect(mathField).toHaveJSProperty('value', 'x+1')
  await page.getByRole('button', { name: '下一题' }).click()
  await expect(textField).toHaveValue('A concise explanation.')
})

test('student logout removes the protected session and no JavaScript-readable token remains', async ({ page }) => {
  const clientErrors: string[] = []
  page.on('pageerror', (error) => clientErrors.push(error.message))
  await establishStudentSession(page)
  await page.goto(`${webBaseUrl}/student`)
  await expect(page.getByRole('heading', { name: '我的作业' })).toBeVisible()
  await expect(page.getByRole('link', { name: '进入作答' }).first()).toBeVisible()

  await page.getByRole('button', { name: '退出登录' }).click()
  expect(clientErrors).toEqual([])
  await expect.poll(async () => {
    const response = await page.request.get(`${webBaseUrl}/api/auth/session`)
    const body = await response.text()
    return body ? JSON.parse(body) : null
  }).toBeNull()
  await expect(page).toHaveURL(`${webBaseUrl}/`)
  await expect(page.evaluate(() => document.cookie)).resolves.not.toContain('edu_access_token')
  await expect(page.evaluate(() => document.cookie)).resolves.not.toContain('access_token')
  await expect(page.locator('a[href="/student"]').first()).toBeVisible()
})

test('student submits, teacher reviews and publishes, then teacher approves the student appeal through browsers', async ({ browser }) => {
  test.setTimeout(60_000)
  const studentContext = await browser.newContext()
  const teacherContext = await browser.newContext()
  const studentPage = await studentContext.newPage()
  const teacherPage = await teacherContext.newPage()
  try {
    await establishStudentSession(studentPage)
    await studentPage.goto(`${webBaseUrl}/student`)
    const assignment = studentPage.locator('article', {
      has: studentPage.getByRole('heading', { name: 'Expression equivalence' }),
    })
    await assignment.getByRole('link', { name: '进入作答' }).click()
    await studentPage.getByLabel('数学答案').fill('x+1')
    await expect(studentPage.getByText('同步状态：已同步')).toBeVisible()
    await studentPage.getByRole('button', { name: '提交作业' }).click()
    await expect(studentPage.getByText('同步状态：已提交')).toBeVisible()

    await establishTeacherSession(teacherPage)
    await teacherPage.goto(`${webBaseUrl}/teacher/reviews`)
    await expect(teacherPage.getByRole('heading', { name: '复核队列' })).toBeVisible()
    await teacherPage.getByRole('button', { name: '查看证据' }).click()
    await expect(teacherPage.getByRole('heading', { name: '复核详情' })).toBeVisible()
    await teacherPage.getByRole('button', { name: '保存复核决策' }).click()
    await expect(teacherPage.getByText('复核决策已保存。')).toBeVisible()

    await teacherPage.getByRole('button', { name: '发布此学生成绩' }).click()
    await expect(teacherPage.getByText('学生成绩已发布。')).toBeVisible()

    await studentPage.reload()
    await expect(studentPage.getByRole('region', { name: '已发布反馈' })).toBeVisible()
    await studentPage.getByLabel('申诉理由').fill('Please review the equivalent expression.')
    await studentPage.getByRole('button', { name: '提交申诉' }).click()
    await expect(studentPage.getByText('申诉已提交，教师会查看评分证据后处理。')).toBeVisible()

    await teacherPage.goto(`${webBaseUrl}/teacher/appeals`)
    await expect(teacherPage.getByRole('heading', { name: '学生申诉' })).toBeVisible()
    await teacherPage.getByRole('button', { name: '处理申诉' }).click()
    await teacherPage.getByRole('button', { name: '保存申诉决定' }).click()
    await expect(teacherPage.getByText('申诉已批准，已为学生创建订正机会。')).toBeVisible()
  } finally {
    await studentContext.close()
    await teacherContext.close()
  }
})

test('teacher creates an M1 draft question through the browser', async ({ page }) => {
  await establishTeacherSession(page)
  await page.goto(`${webBaseUrl}/teacher`)
  await page.getByRole('link', { name: '题库' }).click()
  await expect(page).toHaveURL(`${webBaseUrl}/teacher#questions`)
  await expect(page.getByRole('heading', { name: 'Expand x plus one' })).toBeVisible()

  await page.getByLabel('题目标题').fill('Browser addition')
  await page.getByLabel('题干').fill('What is 2 + 3?')
  await page.getByLabel('正确答案').fill('5')
  await page.getByRole('button', { name: '创建草稿题目' }).click()

  await expect(page.getByText('草稿题目已创建')).toBeVisible()
  const createdQuestion = page.locator('article', {
    has: page.getByRole('heading', { name: 'Browser addition' }),
  })
  await expect(createdQuestion).toContainText('草稿')
})

test('teacher creates, tests, and publishes guided E1 through E4 questions with current policies', async ({ page }) => {
  await establishTeacherSession(page)
  await page.goto(`${webBaseUrl}/teacher#questions`)

  const scenarios = [
    {
      type: 'E1', title: 'Browser E1', fill: async () => page.getByLabel('可接受答案').fill('cat'),
      cases: [
        ['correct', 'cat', 'auto_accepted', 1, { criterion: 'accepted_answers', matched: true, max_score: 1 }],
        ['incorrect', 'dog', 'auto_rejected', 0, { criterion: 'accepted_answers', matched: false, max_score: 1 }],
        ['empty', '', 'auto_rejected', 0, { criterion: 'accepted_answers', matched: false, max_score: 1 }],
        ['boundary', ' CAT. ', 'auto_accepted', 1, { criterion: 'accepted_answers', matched: true, max_score: 1 }],
      ],
    },
    { type: 'E2', title: 'Browser E2', fill: async () => {
      await page.getByLabel('词元').fill('go')
      await page.getByLabel('可接受词形').fill('went')
    }, cases: [
      ['correct', 'went', 'auto_accepted', 1, { criterion: 'accepted_forms', matched: true, max_score: 1 }],
      ['incorrect', 'go', 'auto_rejected', 0, { criterion: 'accepted_forms', matched: false, max_score: 1 }],
      ['empty', '', 'auto_rejected', 0, { criterion: 'accepted_forms', matched: false, max_score: 1 }],
      ['boundary', ' WENT. ', 'auto_accepted', 1, { criterion: 'accepted_forms', matched: true, max_score: 1 }],
    ] },
    { type: 'E3', title: 'Browser E3', fill: async () => page.getByRole('radio', { name: '启用语法反馈', exact: true }).check(), cases: [
      ['correct', 'I go.', 'needs_review', 0, { criterion: 'grammar_assistance', requires_review: true }],
      ['incorrect', 'I went.', 'needs_review', 0, { criterion: 'grammar_assistance', requires_review: true }],
      ['empty', '', 'needs_review', 0, { criterion: 'grammar_assistance', requires_review: true }],
      ['boundary', 'I go.', 'needs_review', 0, { criterion: 'grammar_assistance', requires_review: true }],
      ['grammar_feedback', 'I go.', 'needs_review', 0, { criterion: 'grammar_assistance', requires_review: true }],
    ] },
    { type: 'E4', title: 'Browser E4', fill: async () => {
      await page.getByLabel('评分点名称').fill('cause')
      await page.getByLabel('证据短语').fill('bridge closed')
    }, cases: [
      ['correct', 'The bridge closed.', 'needs_review', 1, { criterion: 'scoring_point_review', requires_review: true, max_score: 1, criteria: [{ code: 'cause', passed: true, score: 1, max_score: 1 }] }],
      ['incorrect', 'The road opened.', 'needs_review', 0, { criterion: 'scoring_point_review', requires_review: true, max_score: 1, criteria: [{ code: 'cause', passed: false, score: 0, max_score: 1 }] }],
      ['empty', '', 'needs_review', 0, { criterion: 'scoring_point_review', requires_review: true, max_score: 1, criteria: [{ code: 'cause', passed: false, score: 0, max_score: 1 }] }],
      ['boundary', 'The bridge closed.', 'needs_review', 1, { criterion: 'scoring_point_review', requires_review: true, max_score: 1, criteria: [{ code: 'cause', passed: true, score: 1, max_score: 1 }] }],
      ['needs_review', 'The bridge closed.', 'needs_review', 1, { criterion: 'scoring_point_review', requires_review: true, max_score: 1, criteria: [{ code: 'cause', passed: true, score: 1, max_score: 1 }] }],
    ] },
  ]

  for (const scenario of scenarios) {
    await page.getByLabel('题型', { exact: true }).selectOption(scenario.type)
    await page.getByLabel('题目标题').fill(scenario.title)
    await page.getByLabel('题干').fill('Answer the question.')
    await scenario.fill()
    const requestPromise = page.waitForRequest((request) => (
      request.url().endsWith('/api/core/v1/questions') && request.method() === 'POST'
    ))
    await page.getByRole('button', { name: '创建草稿题目' }).click()
    const request = await requestPromise
    if (scenario.type === 'E4') {
      expect(request.postDataJSON()).toMatchObject({ question_type: 'E4', policy_version: '2' })
    }
    await expect(page.getByText('草稿题目已创建')).toBeVisible()
    if (scenario.type === 'E1') {
      await page.getByRole('button', { name: '加载建议测试' }).click()
      await expect(page.getByRole('button', { name: '使用正确答案模板' })).toBeVisible()
      await page.getByRole('button', { name: '使用正确答案模板' }).click()
      await expect(page.getByLabel('学生答案')).toHaveValue('cat')
      await expect(page.getByRole('heading', { name: '预览结果：auto_accepted · 1 分' })).toBeVisible()
    }
    for (const [category, answer, decision, score] of scenario.cases) {
      await page.getByLabel('用例类别').selectOption(category)
      await page.getByLabel('学生答案').fill(answer)
      await page.getByRole('button', { name: '刷新测试预览' }).click()
      await expect(page.getByRole('heading', { name: `预览结果：${decision} · ${score} 分` })).toBeVisible()
      await page.getByRole('button', { name: '添加测试用例' }).click()
      await expect(page.getByText('测试用例已添加')).toBeVisible()
    }
    await page.getByRole('button', { name: '运行测试' }).click()
    await expect(page.getByText('全部测试通过，可以发布。')).toBeVisible()
    await page.getByRole('button', { name: '发布题目版本' }).click()
    await expect(page.getByText('题目版本已发布')).toBeVisible()
  }
})

test('teacher tests and publishes an M1 question through the browser', async ({ page }) => {
  await publishAddition(page, 'Browser publishable addition', 'What is 2 + 3?')
})

test('teacher composes an ordered mathematics assignment and student receives that order', async ({ page, request }) => {
  await establishTeacherSession(page)
  await page.goto(`${webBaseUrl}/teacher`)
  await page.getByRole('navigation', { name: '教师工作区' }).getByRole('link', { name: '作业' }).click()
  await expect(page).toHaveURL(`${webBaseUrl}/teacher#assignments`)
  await expect(page.getByRole('heading', { name: '创建作业', exact: true })).toBeVisible()

  await page.getByLabel('作业标题').fill('Browser published assignment')
  await page
    .getByLabel('班级', { exact: true })
    .selectOption({ label: 'E2E-7A · E2E Year 7 A' })
  await page.getByLabel('截止时间').fill(new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 16))
  await page.locator('article', {
    has: page.getByRole('heading', { name: 'Expand x plus one' }),
  }).getByRole('button', { name: '添加题目 M2' }).click()
  await page.locator('article', {
    has: page.getByRole('heading', { name: 'Explain your reasoning' }),
  }).getByRole('button', { name: '添加题目 M1' }).click()
  await expect(page.getByText('共 2 题，5 分')).toBeVisible()
  await page.getByRole('button', { name: '创建作业草稿' }).click()

  await expect(page.getByText('作业草稿已创建，请确认后发布。')).toBeVisible()
  await page.getByRole('button', { name: '发布作业', exact: true }).click()
  await expect(page.getByText('作业已发布')).toBeVisible()
  const publishedAssignment = page.locator('article', {
    has: page.getByRole('heading', { name: 'Browser published assignment' }),
  })
  await expect(publishedAssignment).toContainText('已发布')

  const assignmentsResponse = await request.get(`${apiBaseUrl}/v1/assignments`, {
    headers: { Authorization: `Bearer ${TEACHER_TOKEN}` },
  })
  await expectOk(assignmentsResponse, 'read teacher assignments')
  const assignments = await assignmentsResponse.json() as { assignments: Array<{ id: string; title: string }> }
  const assignmentId = assignments.assignments.find((assignment) => assignment.title === 'Browser published assignment')?.id
  expect(assignmentId).toBeTruthy()
  const questionsResponse = await request.get(`${apiBaseUrl}/v1/questions`, {
    headers: { Authorization: `Bearer ${TEACHER_TOKEN}` },
  })
  await expectOk(questionsResponse, 'read teacher question versions')
  const questions = await questionsResponse.json() as { question_versions: Array<{ id: string; title: string }> }
  const expectedVersionIds = ['Expand x plus one', 'Explain your reasoning'].map((title) =>
    questions.question_versions.find((question) => question.title === title)?.id,
  )
  expect(expectedVersionIds).not.toContain(undefined)
  const detail = await assignmentDetail(request, assignmentId!)
  expect(detail.items.map((item) => item.question_version_id)).toEqual(expectedVersionIds)
})

async function publishAddition(page: import('@playwright/test').Page, title: string, prompt: string) {
  await establishTeacherSession(page)
  await page.goto(`${webBaseUrl}/teacher`)
  await page.getByRole('link', { name: '题库' }).click()
  await expect(page.getByRole('heading', { name: 'Expand x plus one' })).toBeVisible()

  await page.getByLabel('题目标题').fill(title)
  await page.getByLabel('题干').fill(prompt)
  await page.getByLabel('正确答案').fill('5')
  await page.getByRole('button', { name: '创建草稿题目' }).click()
  await expect(page.getByText('草稿题目已创建')).toBeVisible()

  await testAndPublishM1(page, 5)
  const publishedQuestion = page.locator('article', {
    has: page.getByRole('heading', { name: title }),
  })
  await expect(publishedQuestion).toContainText('已发布')
}

async function testAndPublishM1(page: Page, expected: number) {
  await page.getByRole('button', { name: '加载建议测试' }).click()
  await expect(page.getByRole('button', { name: '使用正确答案模板' })).toBeVisible()
  await expect(page.getByLabel('学生答案', { exact: true })).toHaveValue(String(expected))
  const categories = [
    ['correct', String(expected), 'auto_accepted', '1'],
    ['incorrect', String(expected - 1), 'auto_rejected', '0'],
    ['empty', '', 'auto_rejected', '0'],
    ['boundary', expected.toFixed(1), 'auto_accepted', '1'],
  ] as const
  for (const [category, answer, decision, score] of categories) {
    await page.getByLabel('用例类别').selectOption(category)
    await page.getByLabel('学生答案').fill(answer)
    await page.getByRole('button', { name: '刷新测试预览' }).click()
    await expect(page.getByRole('heading', { name: `预览结果：${decision} · ${score} 分` })).toBeVisible()
    await page.getByRole('button', { name: '添加测试用例' }).click()
    await expect(page.getByText('测试用例已添加')).toBeVisible()
  }

  await page.getByRole('button', { name: '运行测试' }).click()
  await expect(page.getByText('全部测试通过，可以发布。')).toBeVisible()
  await page.getByRole('button', { name: '发布题目版本' }).click()
  await expect(page.getByText('题目版本已发布')).toBeVisible()
}

function waitForPost(page: Page, path: string) {
  return page.waitForResponse(response => response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/core/v1' + path)
}

async function selectM1ForClass(page: Page, questionTitle: string) {
  await page.getByRole('navigation', { name: '教师工作区' }).getByRole('link', { name: '作业' }).click()
  await expect(page).toHaveURL(`${webBaseUrl}/teacher#assignments`)
  await expect(page.getByRole('heading', { name: '创建作业', exact: true })).toBeVisible()

  await page
    .getByLabel('班级', { exact: true })
    .selectOption({ label: 'E2E-7A · E2E Year 7 A' })
  await page.locator('article', {
    has: page.getByRole('heading', { name: questionTitle }),
  }).getByRole('button', { name: '添加题目 M1' }).click()
}

async function publishAssignment(page: Page, title: string) {
  await page.getByLabel('作业标题').fill(title)
  await page.getByLabel('截止时间').fill(new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 16))
  const created = waitForPost(page, '/assignments')
  await page.getByRole('button', { name: '创建作业草稿' }).click()

  await expect(page.getByText('作业草稿已创建，请确认后发布。')).toBeVisible()
  await page.getByRole('button', { name: '发布作业', exact: true }).click()
  await expect(page.getByText('作业已发布')).toBeVisible()
  const response = await created
  expect(response.ok()).toBe(true)
  return {
    id: (await response.json()).id as string,
    input: response.request().postDataJSON(),
  }
}

test('M1 batch confirmation survives reload and publishes a full score without a comment', async ({ browser, page, request }) => {
  test.setTimeout(90000)
  await publishAddition(page, '两数相加', '2 + 3 等于多少？')
  await selectM1ForClass(page, '两数相加')
  await publishAssignment(page, '随堂练习 · 加法')
  const student = await browser.newPage()
  try {
    await establishStudentSession(student)
    await student.goto(webBaseUrl + '/student')
    await student.locator('article', {
      has: student.getByRole('heading', { name: '随堂练习 · 加法' }),
    }).getByRole('link', { name: '进入作答' }).click()
    const answer = student.getByLabel('答案', { exact: true })
    await answer.fill('5')
    await expect(student.getByText('同步状态：已同步')).toBeVisible()
    await student.getByRole('button', { name: '提交作业' }).click()
    await expect(student.getByText('同步状态：已提交')).toBeVisible()
    const id = new URL(student.url()).pathname.split('/').at(-1)!
    const options = page.getByLabel('复核作业').locator('option', { hasText: '随堂练习 · 加法' })
    async function listDeterministic() {
      await expect(options).toHaveCount(1)
      await page.getByLabel('复核作业').selectOption(id)
      await page.getByLabel('复核原因').selectOption('auto_confirmation')
      const response = page.waitForResponse(r =>
        r.url().includes('/review-tasks?') && r.url().includes(id)
          && r.url().includes('reason=auto_confirmation') && r.request().method() === 'GET')
      await page.getByRole('button', { name: '应用筛选' }).click()
      return (await (await response).json()).review_tasks.length
    }
    await page.goto(webBaseUrl + '/teacher/reviews')
    expect(await listDeterministic()).toBe(1)
    await page.getByRole('checkbox').check()
    await page.getByRole('button', { name: /批量确认/ }).click()
    await expect(page.getByText('确定性答案已批量确认。')).toBeVisible()
    const before = await assignmentDetail(request, id)
    expect(before.grading).toBeUndefined()
    await page.reload()
    expect(await listDeterministic()).toBe(0)
    await expect(page.getByRole('button', {name: '应用筛选'})).toBeEnabled()
    await page.getByRole('link', { name: '管理成绩' }).click()
    await expect(page.getByRole('heading', { name: '随堂练习 · 加法' })).toBeVisible()
    await page.reload()
    await expect(page.getByRole('button', { name: '发布成绩', exact: true })).toBeVisible()
    page.once('dialog', dialog => dialog.accept())
    await page.getByRole('button', { name: '发布成绩', exact: true }).click()
    await expect(page.getByText('已发布 1 份成绩。')).toBeVisible()
    await expect(page.getByRole('button', { name: '发布成绩', exact: true })).toHaveCount(0)
    await expect(page.getByRole('link', { name: 'AI 出变式', exact: true })).toHaveCount(0)
    const after = await assignmentDetail(request, id)
    expect(after.grading?.[0]).toMatchObject({ score: 1, max_score: 1, feedback: [] })
    await student.setViewportSize({width: 375, height: 812})
    await student.reload()
    await expect(student.getByRole('region', { name: '已发布反馈' })).toContainText(/1\s*\/\s*1/)
    await expect(student.getByRole('button', { name: '提交申诉' })).toBeVisible()
    await expect(student.getByText('同步状态：未保存')).toHaveCount(0)
    expect(await student.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await page.getByRole('link', { name: '复用作业' }).click()
    await expect(page.getByLabel('作业标题')).toHaveValue('随堂练习 · 加法 · 副本')
    await expect(page.getByLabel('截止时间')).toHaveValue('')
    await expect(page.getByText('共 1 题，1 分')).toBeVisible()
  } finally {
    await student.close()
  }
})

test('teacher turns a reviewed M1 mistake into an AI variant and assigns only the tested variant to the original class', async ({ page, browser, request }) => {
  test.setTimeout(120_000)
  const prompt = 'A box holds 2 red balls and 3 blue balls. How many balls are in the box?'
  const source = await test.step('Publish a source assignment and submit an incorrect answer', async () => {
    await publishAddition(page, '变式来源题', prompt)
    await selectM1ForClass(page, '变式来源题')
    const assignment = await publishAssignment(page, '错题变式 · 原作业')
    const student = await browser.newPage()
    try {
      await establishStudentSession(student)
      await student.goto(`${webBaseUrl}/student/assignments/${assignment.id}`)
      await expect(student.getByRole('heading', { name: prompt })).toBeVisible()
      await student.getByLabel('答案', { exact: true }).fill('98765')
      await expect(student.getByText('同步状态：已同步')).toBeVisible()
      await student.getByRole('button', { name: '提交作业' }).click()
      await expect(student.getByText('同步状态：已提交')).toBeVisible()
    } finally {
      await student.close()
    }
    return assignment
  })
  const original = await assignmentDetail(request, source.id)
  expect(original.items).toHaveLength(1)
  const variantSource = { assignment_id: source.id, assignment_item_id: original.items[0]!.id }
  const resultsPath = '/teacher/results/' + source.id
  const sourceLink = `${resultsPath}#item-${variantSource.assignment_item_id}`

  await test.step('Only reviewed mistakes can start variant generation', async () => {
    await page.goto(resultsPath)
    const question = page.locator('#item-' + variantSource.assignment_item_id)
    await expect(question).toContainText(prompt)
    const variant = question.getByRole('link', { name: 'AI 出变式', exact: true })
    await expect(variant).toHaveCount(0)
    await page.getByRole('link', { name: /去确认/ }).click()
    await page.getByRole('checkbox').check()
    await page.getByRole('button', { name: /批量确认/ }).click()
    await expect(page.getByText('确定性答案已批量确认。')).toBeVisible()
    await page.getByRole('link', { name: '管理成绩' }).click()
    page.once('dialog', dialog => dialog.accept())
    await page.getByRole('button', { name: '发布成绩', exact: true }).click()
    await expect(page.getByText('已发布 1 份成绩。')).toBeVisible()
    await expect(question).toContainText('1 / 1 人未满分')
    expect((await assignmentDetail(request, source.id)).grading?.[0]?.score).toBe(0)
    await variant.click()
    await expect(page).toHaveURL(`/teacher/ai-questions/new?assignment=${source.id}&item=${variantSource.assignment_item_id}`)
    await expect(page.getByTestId('variant-source')).toContainText(prompt)
    await expect(page.getByRole('link', { name: '返回班级成绩' })).toHaveAttribute('href', sourceLink)
  })

  await test.step('Student self-checks a published mistake without modifying the graded work', async () => {
    const student = await browser.newPage({ viewport: { width: 390, height: 844 } })
    try {
      await establishStudentSession(student)
      await student.goto('/student')
      const practice = student.getByRole('region', { name: '我的错题' })
      const mistake = practice.locator('article', { hasText: prompt })
      await expect(mistake).toContainText('错 1 次')
      await mistake.getByRole('button', { name: '立即试做' }).click()
      const answer = mistake.getByLabel('试做答案', { exact: true })
      await answer.fill('4')
      await mistake.getByRole('button', { name: '检查答案' }).click()
      await expect(mistake).toContainText('再试一次')
      await answer.fill('5')
      await mistake.getByRole('button', { name: '检查答案' }).click()
      await expect(mistake).toContainText('回答正确')
      await expect(mistake).toContainText('不计入正式成绩')
      expect(await student.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      const unchanged = await assignmentDetail(request, source.id)
      expect(unchanged.items).toEqual(original.items)
      expect(unchanged.grading?.[0]?.score).toBe(0)
      await mistake.getByRole('link', { name: '回看原题' }).click()
      await expect(student).toHaveURL(`/student/assignments/${source.id}?item=${original.items[0]!.id}`)
      await expect(student.getByLabel('答案', { exact: true })).toHaveValue('98765')
    } finally {
      await student.close()
    }
  })

  await test.step('Choose a G7 math objective and send only the plan and source references', async () => {
    await page.getByLabel('课程方案').selectOption({ label: 'E2E AI Generation Mathematics' })
    await page.getByLabel('年级').selectOption({ label: 'G7' })
    const subject = page.getByLabel('学科', { exact: true })
    await expect(subject).toBeDisabled()
    await expect(subject).toHaveValue('mathematics')
    const [objectiveId] = await page.getByLabel('课程目标').selectOption({
      label: 'E2E-AI-G7-M1-M2 · Solve Grade 7 arithmetic and expression questions.',
    })
    await expect(page.getByTestId('question-type-M1-standard-increment')).toBeVisible()
    await expect(page.getByTestId('question-type-M2-standard-increment')).toHaveCount(0)
    const created = waitForPost(page, '/ai-question-generation/jobs')
    await page.getByTestId('create-ai-generation-job').click()
    const response = await created
    // Exact comparison excludes student identity, attempt, score, answer and free-form prompts.
    expect(new URL(response.url()).search).toBe('')
    expect(response.request().postDataJSON()).toEqual({
      curriculum_objective_revision_id: objectiveId,
      items: [{ question_type: 'M1', difficulty_band: 'standard' }],
      requested_count: 1,
      variant_source: variantSource,
    })
    expect(response.ok()).toBe(true)
    const job = await response.json()
    expect(job).toMatchObject({ status: 'ready_for_review', succeeded_count: 1, failed_count: 0 })
    expect(job.variant_source).toEqual(variantSource)
    await expect.poll(() => new URL(page.url()).searchParams.get('job')).toBe(job.id)
    await expect(page.getByRole('link', { name: '查看来源原题' })).toHaveAttribute('href', sourceLink)
    await expect(page.getByLabel('目标修订')).toHaveValue(objectiveId!)
    await expect(page.getByLabel('题型')).toHaveValue('M1')
  })

  const variant = await test.step('Review and accept the distinct candidate as a draft', async () => {
    await expect(page.getByTestId('review-decision')).toContainText('可以接受')
    const candidatePrompt = await page.getByLabel('题目提示').inputValue()
    expect(candidatePrompt).not.toBe(prompt)
    expect(candidatePrompt).not.toContain('98765')
    await expect(page.getByTestId('ai-review-preview')).toContainText(candidatePrompt)
    const rule = JSON.parse(await page.getByLabel('评分规则 JSON').inputValue()) as { expected: number }
    // The offline provider returns this solvable problem only when it receives the source prompt.
    expect(candidatePrompt).toContain(`Calculate: ${rule.expected + 7} - 7.`)
    const draftId = new URL(page.url()).searchParams.get('draft')
    const accepted = waitForPost(page, `/ai-generated-questions/${draftId}/accept`)
    await page.getByTestId('accept-candidate').click()
    const response = await accepted
    expect(response.ok()).toBe(true)
    const { accepted_question_version_id: versionId } = await response.json()
    expect(versionId).toBeTruthy()
    expect(versionId).not.toBe(original.items[0]!.question_version_id)
    await expect(page.getByTestId('accepted-notice')).toContainText('已创建题库草稿')
    await page.getByRole('link', { name: '核对这道草稿题' }).click()
    await expect(page).toHaveURL(`/teacher?draft=${versionId}&assignment=${source.id}&item=${variantSource.assignment_item_id}#questions`)
    return { versionId, prompt: candidatePrompt, expected: rule.expected }
  })

  await test.step('Run the four normal M1 checks before publishing the accepted version', async () => {
    await expect(page.getByRole('button', { name: '发布题目版本' })).toBeDisabled()
    const run = waitForPost(page, `/question-versions/${variant.versionId}/test-runs`)
    const publish = waitForPost(page, `/question-versions/${variant.versionId}/publish`)
    await testAndPublishM1(page, variant.expected)
    const result = await (await run).json()
    expect(result.status).toBe('passed')
    expect(result.case_runs.map((item: { category: string }) => item.category).sort())
      .toEqual(['boundary', 'correct', 'empty', 'incorrect'])
    expect(await (await publish).json()).toMatchObject({ id: variant.versionId, status: 'published' })
  })

  await test.step('Send the new question alone to the original classroom', async () => {
    await page.getByRole('button', { name: '用此题组卷', exact: true }).click()
    await expect(page.getByLabel('作业标题')).toHaveValue('错题变式 · 原作业 · 变式训练')
    await expect(page.getByLabel('班级', { exact: true })).toHaveValue(source.input.class_id)
    await expect(page.getByLabel('作业学科')).toHaveValue('mathematics')
    await expect(page.getByLabel('截止时间')).toHaveValue('')
    await expect(page.getByRole('region', { name: '作业题目编排' })).toContainText(variant.prompt)
    const followUp = await publishAssignment(page, '错题变式 · 巩固练习')
    expect(followUp.id).not.toBe(source.id)
    expect(followUp.input).toMatchObject({
      class_id: source.input.class_id, subject: 'mathematics', question_version_ids: [variant.versionId],
    })
    const received = await assignmentDetail(request, followUp.id)
    expect(received.items).toMatchObject([{ question_version_id: variant.versionId, prompt: variant.prompt }])
    expect(received.grading).toBeUndefined()
    expect((await assignmentDetail(request, source.id)).items).toEqual(original.items)
    const student = await browser.newPage()
    try {
      await establishStudentSession(student)
      await student.goto('/student')
      const practice = student.getByRole('region', { name: '我的错题' })
      const mistake = practice.locator('article', { hasText: prompt })
      await expect(mistake).toContainText('错题变式 · 巩固练习')
      await expect(mistake.getByRole('button', { name: '立即试做' })).toHaveCount(0)
      await mistake.getByRole('link', { name: '练习变式题' }).click()
      await expect(student).toHaveURL(`/student/assignments/${followUp.id}?item=${received.items[0]!.id}`)
      await expect(student.getByRole('heading', { name: variant.prompt })).toBeVisible()
      await student.getByLabel('答案', { exact: true }).fill(String(variant.expected))
      await expect(student.getByText('同步状态：已同步')).toBeVisible()
    } finally {
      await student.close()
    }
  })
})

test('mixed submission requires both review types and can become a targeted follow-up', async ({ page, browser }) => {
  test.setTimeout(60000)
  const student = await browser.newPage()
  try {
    await establishStudentSession(student)
    await student.goto(webBaseUrl + '/student')
    await student.locator('article', {
      has: student.getByRole('heading', { name: 'Draft isolation' }),
    }).getByRole('link', { name: '进入作答' }).click()
    await student.getByLabel('数学答案').fill('x+2')
    await expect(student.getByText('同步状态：已同步')).toBeVisible()
    await student.getByRole('button', { name: '下一题' }).click()
    await student.getByLabel('答案', {exact: true}).fill('0')
    await expect(student.getByText('同步状态：已同步')).toBeVisible()
    await student.getByRole('button', { name: '提交作业' }).click()
    await expect(student.getByText('同步状态：已提交')).toBeVisible()
    const id = new URL(student.url()).pathname.split('/').at(-1)!
    await establishTeacherSession(page)
    await page.goto(webBaseUrl + '/teacher/results/' + id)
    await page.getByRole('link', { name: /去复核/ }).click()
    await page.getByRole('button', { name: '查看证据' }).click()
    await page.getByRole('button', { name: '保存复核决策' }).click()
    await expect(page.getByText('复核决策已保存。')).toBeVisible()
    await expect(page.getByRole('button', { name: '发布此学生成绩' })).toHaveCount(0)
    await page.getByRole('button', { name: '继续确认自动评分' }).click()
    await page.getByRole('checkbox').check()
    await page.getByRole('button', { name: /批量确认/ }).click()
    await expect(page.getByText('确定性答案已批量确认。')).toBeVisible()
    await page.getByRole('link', { name: '管理成绩' }).click()
    await expect(page.getByRole('button', { name: '发布成绩', exact: true })).toBeVisible()
    page.once('dialog', dialog => dialog.accept())
    await page.getByRole('button', { name: '批量发布成绩 (1)' }).click()
    await expect(page.getByText('已发布 1 份成绩。')).toBeVisible()
    await page.getByRole('link', { name: /创建巩固练习/ }).click()
    await expect(page.getByLabel('作业标题')).toHaveValue('Draft isolation · 错题巩固')
    await expect(page.getByLabel('截止时间')).toHaveValue('')
    await expect(page.getByRole('button', { name: '移除 M1' })).toBeVisible()
  } finally {
    await student.close()
  }
})
