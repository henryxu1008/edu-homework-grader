<script setup lang="ts">
import { computed } from 'vue'
import { questionLink, type FollowUpResult, type PracticeFollowUp, type PracticeLocation } from '../../lib/student-api'

const props = defineProps<{ record: PracticeFollowUp }>()
const last = computed(() => props.record.retest ?? props.record.new_question)
const actions = {
  review_feedback: '先看老师的反馈，找出需要修改的那一步。',
  try_new: '换一道新题，试着用上订正时学到的方法。',
  await_new: '等下次有同一知识点的新题时再检验。',
  await_result: '等老师公布结果后，刷新这里查看下一步。',
  review: '回看原题，先不看答案，试着说出解题步骤。',
  wait_retest: '按老师的安排完成作业，到复测时间再用新题检验。',
  take_retest: '做一道不同的新题，看看还记得多少。',
  await_retest: '暂时没有可做的复测题，下次用另一份作业里的新题复测。',
  reflect: '回想一下，这次是怎样避开原来的错误的？'
}
const reasons = {
  first_miss: '首次作答未满分。',
  correction_miss: '最近一次订正仍未满分。',
  correction_full: '订正已满分，还需要用不同的新题检验。',
  submitted: '符合条件的作业已提交，结果尚未公布。',
  review_due: '知识点已到复习时间。复习和间隔复测分开计算。',
  new_full: '新题首次作答满分，距离公布还不满 14 天。',
  retest_due: '新题首次满分公布已满 14 天。',
  retest_full: '这次间隔复测首次作答满分。'
}
const focusLabels = { source: '原错题', new_question: '新题', retest: '复测题' }
const step = computed(() => {
  const value = props.record.next_step
  if (value?.version !== 'practice-next-step-v1' || !Object.hasOwn(actions, value.action)
    || !Object.hasOwn(reasons, value.reason) || !Object.hasOwn(focusLabels, value.focus)) return null
  const focus = props.record[value.focus]
  if (!focus) return null
  const feedback = value.action === 'review_feedback' || value.action === 'review'
  return {
    instruction: actions[value.action],
    reason: (value.action === 'review_feedback' ? focusLabels[value.focus] : '') + reasons[value.reason],
    feedback: feedback ? focus : null,
    pending: value.action === 'await_result'
  }
})

function locationText(location: PracticeLocation) {
  return `《${location.assignment_title}》第 ${location.position} 题`
}

function resultText(result: FollowUpResult) {
  const first = result.full_score ? '满分' : '未满分'
  if (!result.correction) return first
  return first + (result.correction === 'full' ? ' · 最新订正满分' : ' · 最新订正未满分')
}
</script>

<template>
  <div class="follow-up" role="group" aria-label="错题跟进记录">
    <div class="history">
      <span>
        <NuxtLink :to="questionLink(record.source)" :title="locationText(record.source)">
          原错题
        </NuxtLink>
        <template v-if="record.correction"> · 订正{{ record.correction === 'full' ? '满分' : '未满分' }}</template>
        <template v-else> · 暂无已公布的订正</template>
      </span>
      <NuxtLink v-if="record.new_question" :to="questionLink(record.new_question)"
        :title="locationText(record.new_question)">
        新题首次作答{{ resultText(record.new_question) }}
      </NuxtLink>
      <span v-else>新题尚未验证</span>
      <NuxtLink v-if="record.retest" :to="questionLink(record.retest)"
        :title="locationText(record.retest)">
        间隔 {{ record.retest.interval_days }} 天复测，首次作答{{ resultText(record.retest) }}
      </NuxtLink>
      <span v-else-if="record.retest_in_days === 0">{{ step?.pending ? '复测待公布' : '已可复测' }}</span>
      <span v-else-if="record.retest_in_days != null && record.retest_in_days > 0">{{ record.retest_in_days }} 天后可复测</span>
      <span v-else>复测尚未验证</span>
    </div>
    <div v-if="step" class="advice">
      <strong>下一步</strong> · {{ step.instruction }}
      <p>{{ step.reason }}</p>
      <NuxtLink v-if="step.feedback" class="button secondary compact" :to="questionLink(step.feedback)">
        回看反馈{{ locationText(step.feedback) }}
      </NuxtLink>
    </div>
    <template v-else-if="!record.next_step">
      <p v-if="record.new_question?.correction || record.retest?.correction">打开题目可查看最近公布的反馈。</p>
      <p v-if="last?.correction === 'full' && !last?.full_score">已订正至满分。下次做一道不同的新题，再检验一次。</p>
      <p v-else-if="last?.correction === 'miss'">最近一次订正仍未满分，请先查看老师的反馈。</p>
      <p v-else-if="record.retest && !record.retest.full_score">先回看复测题的反馈，找出错因后再练习。</p>
      <p v-else-if="record.retest?.full_score">本轮复测已完成。试着说说这次是怎样避开原来那个错误的。</p>
      <p v-else-if="record.new_question && !record.new_question.full_score">先回看新题的反馈，找出错因后再练习。</p>
      <p v-else-if="!record.new_question && record.correction !== 'full'">对照老师的反馈，检查原题中出错的步骤。</p>
      <p v-else-if="record.retest_in_days != null && record.retest_in_days > 0">请照常完成其他作业。</p>
      <p v-else-if="record.retest_in_days === 0 && !record.target">下次用另一份作业里的新题复测。如果已经提交，请等老师公布结果。</p>
      <p v-else-if="!record.retest && !record.target">下次遇到同一知识点的新题时再试一试。</p>
    </template>
    <NuxtLink v-if="record.target" class="button secondary compact" :to="questionLink(record.target)">
      {{ step?.feedback ? '回看后' : '' }}{{ record.retest_in_days === 0 ? '去做复测题' : '去做新题' }}{{ locationText(record.target) }}
    </NuxtLink>
  </div>
</template>

<style scoped>
.follow-up { width: 100%; min-width: 0; font-size: 13px; color: #52617b; }
.history { display: flex; flex-wrap: wrap; gap: 4px 16px; line-height: 1.8; }
.history a { color: #4149ad; text-decoration: underline; text-underline-offset: 3px; }
.follow-up p { color: inherit; margin-top: 4px; font-size: inherit; }
.advice { margin-top: 8px; line-height: 1.65; }
.advice strong { color: var(--ink); }
.button { margin-top: 8px; max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
@media (max-width: 600px) {
  .history { align-items: start; flex-direction: column; line-height: 2; }
  .button { min-height: 44px; }
}
</style>
