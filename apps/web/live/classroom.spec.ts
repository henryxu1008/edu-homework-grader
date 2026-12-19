import { expect, test as base, type Page } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

const test = base.extend<{ student: Page }>({
  student: async ({ browser, baseURL }, use) => {
    const context = await browser.newContext({ baseURL, viewport: { width: 375, height: 812 } })
    try {
      await use(await context.newPage())
    } finally {
      await context.close()
    }
  },
})

type Role = 'teacher' | 'student'
type RealmUser = { username: string, credentials: { type: string, value: string }[] }
type Question = {
  type: 'M1' | 'M2' | 'E1' | 'E4'
  prompt: string
  configure?: (page: Page) => Promise<void>
  response: string
  score: number
  cases: [category: string, answer: string, decision: string, score: number][]
}

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const article = (page: Page, title: string) => page.getByRole('article').filter({
  has: page.getByRole('heading', { name: title, exact: true }),
})

async function login(page: Page, role: Role) {
  await page.goto('/' + role)
  await expect(page).toHaveURL(url =>
    url.origin === 'http://localhost:28080'
    && url.pathname === '/realms/edu-grader/protocol/openid-connect/auth'
    && url.searchParams.get('client_id') === 'edu-grader-web'
    && url.searchParams.get('code_challenge_method') === 'S256')
  const username = 'pilot-' + role
  const file = new URL('../../../infra/keycloak/edu-grader-realm.json', import.meta.url)
  const { users } = JSON.parse(readFileSync(file, 'utf8')) as { users: RealmUser[] }
  const password = users.find(user => user.username === username)
    ?.credentials.find(credential => credential.type === 'password')?.value
  if (!password) throw new Error('Missing development login')
  const form = page.locator('#kc-form-login')
  await form.locator('[name=username]').fill(username)
  await form.locator('[name=password]').fill(password)
  await form.locator('[type=submit]').click()
  await expect(page).toHaveURL('/' + role)
  const session = await page.request.get('/api/auth/session')
  expect(session.ok()).toBe(true)
  const identity = await session.json()
  expect(identity.role).toBe(role)
  return { id: identity.id, tenant: identity.tenant_id }
}

async function logout(page: Page) {
  await button(page, '退出登录').click()
  await expect(page).toHaveURL('/')
  const session = await page.request.get('/api/auth/session')
  expect(session.ok()).toBe(true)
  expect(Boolean(JSON.parse(await session.text() || 'null'))).toBe(false)
}

const m1: Question = {
  type: 'M1',
  prompt: '计算 2 + 3。',
  configure: page => field(page, '正确答案').fill('5'),
  response: '5',
  score: 1,
  cases: [
    ['correct', '5', 'auto_accepted', 1],
    ['incorrect', '4', 'auto_rejected', 0],
    ['empty', '', 'auto_rejected', 0],
    ['boundary', '5.0', 'auto_accepted', 1],
  ],
}

const math = (mathjson: unknown) => JSON.stringify({ format: 'mathjson-v1', mathjson })
let deepExpression: unknown = 1
for (let i = 0; i < 22; i++) deepExpression = ['Negate', deepExpression]

const m2: Question = {
  type: 'M2',
  prompt: '化简 2x − x + 1，结果写成展开式。',
  response: 'x+1',
  score: 1,
  cases: [
    ['correct', math(['Add', 'x', 1]), 'auto_accepted', 1],
    ['incorrect', math(['Add', 'x', 2]), 'auto_rejected', 0],
    ['empty', math(null), 'needs_review', 0],
    ['boundary', math(['Add', 1, 'x']), 'auto_accepted', 1],
    ['invalid_ast', math(['Divide', 1, 0]), 'needs_review', 0],
    ['invalid_mathjson', math(['Add']), 'needs_review', 0],
    ['resource_limit', math(deepExpression), 'needs_review', 0],
  ],
}

const e1: Question = {
  type: 'E1',
  prompt: '用英文写出“猫”的单数形式。',
  configure: page => field(page, '可接受答案').fill('cat'),
  response: 'dog',
  score: 0,
  cases: [
    ['correct', 'cat', 'auto_accepted', 1],
    ['incorrect', 'dog', 'auto_rejected', 0],
    ['empty', '', 'auto_rejected', 0],
    ['boundary', ' CAT. ', 'auto_accepted', 1],
  ],
}

const e4: Question = {
  type: 'E4',
  prompt: 'The bridge closed, so Sam took another route. Why did Sam change routes?',
  configure: async page => {
    await field(page, '评分点名称').fill('cause')
    await field(page, '证据短语').fill('bridge closed')
  },
  response: 'Because the bridge closed.',
  score: 1,
  cases: [
    ['correct', 'The bridge closed.', 'needs_review', 1],
    ['incorrect', 'The road opened.', 'needs_review', 0],
    ['empty', '', 'needs_review', 0],
    ['boundary', 'BRIDGE CLOSED!', 'needs_review', 1],
    ['needs_review', 'Because the bridge closed.', 'needs_review', 1],
  ],
}

async function publishQuestion(page: Page, title: string, question: Question) {
  await page.getByRole('navigation', { name: '教师工作区' }).getByRole('link', { name: '题库' }).click()
  await field(page, '题目标题').fill(title)
  await field(page, '题干').fill(question.prompt)
  await field(page, '题型').selectOption(question.type)
  await question.configure?.(page)
  await button(page, '创建草稿题目').click()
  await expect(page.getByText('草稿题目已创建')).toBeVisible()
  const advanced = question.type === 'M2'
  if (advanced) {
    await page.getByRole('checkbox', { name: '使用高级 JSON 输入' }).check()
  } else {
    await button(page, '加载建议测试').click()
    await expect(button(page, '使用正确答案模板')).toBeEnabled()
  }
  for (const [category, answer, decision, score] of question.cases) {
    await test.step(question.type + ' · ' + category, async () => {
      await field(page, '用例类别').selectOption(category)
      await field(page, advanced ? '高级学生答案 JSON' : '学生答案').fill(answer)
      const [response] = await Promise.all([
        page.waitForResponse(result => result.url().endsWith('/test-case-preview')),
        button(page, '刷新测试预览').click(),
      ])
      if (!response.ok()) {
        await test.step('评分预览 HTTP ' + response.status(), async () => expect(response.ok()).toBe(true))
      }
      const preview = await response.json()
      if (question.type === 'E4') {
        // A dependency failure also produces needs_review. Verify the actual scoring point.
        expect(preview.evidence.criteria[0].code).toBe('cause')
        const similarity = preview.evidence.signals[0].highest_similarity
        expect(Number.isFinite(similarity)).toBe(true)
        if (category === 'boundary') expect(similarity).toBeCloseTo(1, 5)
      }
      expect(preview.decision).toBe(decision)
      expect(preview.score).toBe(score)
      await expect(page.getByRole('heading', {
        name: '预览结果：' + decision + ' · ' + score + ' 分',
      })).toBeVisible()
      await button(page, '添加测试用例').click()
      await expect(page.getByText('测试用例已添加')).toBeVisible()
    })
  }
  await button(page, '运行测试').click()
  await expect(page.getByText('全部测试通过，可以发布。')).toBeVisible({ timeout: 60_000 })
  await button(page, '发布题目版本').click()
  await expect(page.getByText('题目版本已发布')).toBeVisible()
  await expect(article(page, title)).toContainText('已发布')
}

async function assign(page: Page, title: string, question: Question) {
  await page.getByRole('navigation', { name: '教师工作区' }).getByRole('link', { name: '作业' }).click()
  await field(page, '作业标题').fill(title)
  await field(page, '班级').selectOption({ label: 'LIVE-7A · 七年级联调班' })
  await field(page, '作业学科').selectOption(question.type.startsWith('M') ? 'mathematics' : 'english')
  await field(page, '截止时间').fill(new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 16))
  await article(page, title + ' ' + question.type)
    .getByRole('button', { name: '添加题目 ' + question.type }).click()
  await button(page, '创建作业草稿').click()
  await expect(page.getByText('作业草稿已创建，请确认后发布。')).toBeVisible()
  await button(page, '发布作业').click()
  await expect(page.getByText('作业已发布')).toBeVisible()
  await expect(article(page, title)).toContainText('已发布')
}

async function answer(page: Page, value: string, formula = false) {
  const [saved] = await Promise.all([
    page.waitForResponse(response =>
      response.url().includes('/answers/') && response.request().method() === 'PUT'),
    field(page, formula ? '数学答案' : '答案').fill(value),
  ])
  expect(saved.ok()).toBe(true)
  await expect(page.getByText('同步状态：已同步')).toBeVisible()
}

async function studentState(page: Page) {
  const response = await page.request.get('/api/core/v1' + new URL(page.url()).pathname)
  expect(response.ok()).toBe(true)
  const detail = await response.json()
  return {
    attempt: detail.attempt.attempt_number,
    status: detail.status,
    openAppeal: detail.has_open_appeal,
    grades: detail.grading?.map((grade: { score: number, max_score: number }) => [grade.score, grade.max_score]),
  }
}

async function review(page: Page, score: number, manual = false) {
  await page.getByRole('link', { name: manual ? /^去复核/ : /^去确认/ }).click()
  await button(page, '查看证据').click()
  await expect(page.locator('#review-detail .evidence strong').last()).toHaveText(score + ' / 1')
  await page.getByText('查看评分规则、证据与复核记录', { exact: true }).click()
  const result = page.getByRole('heading', { name: '评分结果', exact: true }).locator('xpath=following-sibling::pre[1]')
  const grading = JSON.parse(await result.innerText())
  expect(grading.requires_review).toBe(manual)
  expect(grading.decision).toBe(manual ? 'needs_review' : score ? 'auto_accepted' : 'auto_rejected')
  if (manual) {
    expect(typeof grading.evidence.signals[0].highest_similarity).toBe('number')
    await expect(page.getByRole('checkbox')).toHaveCount(0)
    await button(page, '保存复核决策').click()
    await expect(page.getByText('复核决策已保存。')).toBeVisible()
    return
  }
  await expect(page.getByRole('checkbox')).toHaveCount(1)
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: /^批量确认/ }).click()
  await expect(page.getByText('确定性答案已批量确认。')).toBeVisible()
}

async function release(page: Page) {
  await page.getByRole('link', { name: '管理成绩', exact: true }).click()
  const publish = button(page, '发布成绩')
  await expect(publish).toBeEnabled()
  page.once('dialog', dialog => dialog.accept())
  await publish.click()
  await expect(page.getByText('已发布 1 份成绩。')).toBeVisible()
  await expect(publish).toHaveCount(0)
}

async function appealAndCorrect(teacher: Page, student: Page, title: string) {
  const assignmentId = new URL(student.url()).pathname.split('/').at(-1)
  const published = student.getByRole('region', { name: '已发布反馈' })
  await test.step('学生发起申诉，刷新后保留待处理状态', async () => {
    await field(student, '申诉理由').fill('我想订正这道词汇题，请老师复核。')
    await button(student, '提交申诉').click()
    const receipt = student.getByText('申诉已提交，教师会查看评分证据后处理。')
    await expect(receipt).toBeVisible()
    await student.reload()
    await expect(receipt).toBeVisible()
    expect((await studentState(student)).openAppeal).toBe(true)
    await expect(button(student, '提交申诉')).toHaveCount(0)
  })
  await test.step('教师批准申诉并开放订正', async () => {
    await teacher.goto('/teacher/appeals')
    await article(teacher, title).getByRole('button', { name: '处理申诉' }).click()
    await field(teacher, '申诉决定').selectOption({ label: '批准并创建订正机会' })
    await button(teacher, '保存申诉决定').click()
    await expect(teacher.getByText('申诉已批准，已为学生创建订正机会。')).toBeVisible()
  })
  await test.step('学生订正并提交，复核期间只显示上次已发布成绩', async () => {
    await student.goto('/student')
    await article(student, title).getByRole('link', { name: '开始订正' }).click()
    await expect(published).toContainText('上次成绩')
    await expect(published).toContainText('0 / 1 分')
    await answer(student, 'Cat.')
    await button(student, '提交订正').click()
    await expect(student.getByText('同步状态：订正已提交，等待教师复核')).toBeVisible()
    await student.reload()
    await expect(published).toContainText('上次成绩')
    expect(await studentState(student)).toEqual({
      attempt: 2, status: 'correction_pending_review', openAppeal: false, grades: [[0, 1]],
    })
  })
  await test.step('教师复核订正并再次发布，学生查看新分数', async () => {
    await teacher.goto('/teacher/results/' + assignmentId)
    await review(teacher, 1)
    expect((await studentState(student)).grades).toEqual([[0, 1]])
    await release(teacher)
    await student.reload()
    await expect(published).toContainText('订正成绩')
    await expect(published).toContainText('1 / 1 分')
    expect(await studentState(student)).toEqual({
      attempt: 2, status: 'completed', openAppeal: false, grades: [[1, 1]],
    })
  })
}

test('smoke 双角色真实登录、选择班级与独立登出', async ({ page: teacher, student }) => {
  const teacherIdentity = await test.step('教师登录 Keycloak', () => login(teacher, 'teacher'))
  await test.step('教师选择联调班级', async () => {
    await teacher.getByRole('navigation', { name: '教师工作区' }).getByRole('link', { name: '作业' }).click()
    await field(teacher, '班级').selectOption({ label: 'LIVE-7A · 七年级联调班' })
  })
  const studentIdentity = await test.step('学生登录 Keycloak', () => login(student, 'student'))
  expect(teacherIdentity.tenant).toBe(studentIdentity.tenant)
  expect(teacherIdentity.id).not.toBe(studentIdentity.id)
  await expect(student.getByRole('heading', { name: '我的作业' })).toBeVisible()
  await test.step('学生退出课序，教师仍在线', async () => {
    await logout(student)
    const session = await teacher.request.get('/api/auth/session')
    expect((await session.json()).role).toBe('teacher')
  })
  await test.step('教师退出课序', () => logout(teacher))
})

for (const question of [m1, m2, e1, e4]) {
  const { type, score } = question
  const reviewMode = type === 'E4' ? '人工复核' : '批量确认'
  const extra = type === 'E1' ? '、申诉与订正' : ''
  test(type + ' 真实登录、出题、布置、提交、' + reviewMode + '与成绩发布' + extra, async ({ page: teacher, student }) => {
    const title = '课堂联调 ' + type + ' ' + randomUUID().slice(0, 8)
    await test.step('教师登录 Keycloak', () => login(teacher, 'teacher'))
    await test.step('教师新建并测试发布 ' + type, () => publishQuestion(teacher, title + ' ' + type, question))
    await test.step('教师布置作业', () => assign(teacher, title, question))
    await test.step('学生登录 Keycloak', () => login(student, 'student'))
    await test.step('学生手机端保存并提交，刷新后仍已提交', async () => {
      await article(student, title).getByRole('link', { name: '进入作答' }).click()
      await answer(student, question.response, type === 'M2')
      await button(student, '提交作业').click()
      await expect(student.getByText('同步状态：已提交')).toBeVisible()
      await student.reload()
      await expect(student.getByText('同步状态：已提交')).toBeVisible()
      await expect(student.getByRole('region', { name: '已发布反馈' })).toHaveCount(0)
      expect((await studentState(student)).grades).toBeUndefined()
    })
    await test.step('教师查看证据并' + reviewMode + '，发布前学生仍看不到评分', async () => {
      await article(teacher, title).getByRole('link', { name: '管理成绩' }).click()
      await review(teacher, score, type === 'E4')
      expect((await studentState(student)).grades).toBeUndefined()
    })
    await test.step('教师正式发布成绩', () => release(teacher))
    await test.step('学生查看已发布成绩与申诉入口', async () => {
      await student.reload()
      const feedback = student.getByRole('region', { name: '已发布反馈' })
      await expect(feedback).toContainText(score + ' / 1 分')
      if (type === 'M1') await expect(feedback.locator('.teacher-note')).toHaveCount(0)
      await expect(button(student, '提交申诉')).toBeVisible()
      expect((await studentState(student)).grades).toEqual([[score, 1]])
      expect(await student.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    })
    if (type === 'E1') await appealAndCorrect(teacher, student, title)
    await test.step('师生分别退出课序', async () => {
      await logout(student)
      await logout(teacher)
    })
  })
}
