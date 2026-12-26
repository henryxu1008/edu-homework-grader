<script setup lang="ts">
import { computed } from 'vue'
import { questionLink, type FollowUpResult, type PracticeFollowUp, type PracticeLocation } from '../../lib/student-api'

const props = defineProps<{ record: PracticeFollowUp }>()
const last = computed(() => props.record.retest ?? props.record.new_question)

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
      <span v-else-if="record.retest_in_days === 0">已可复测</span>
      <span v-else-if="record.retest_in_days != null && record.retest_in_days > 0">{{ record.retest_in_days }} 天后可复测</span>
      <span v-else>复测尚未验证</span>
    </div>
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
    <NuxtLink v-if="record.target" class="button secondary compact" :to="questionLink(record.target)">
      {{ record.retest_in_days === 0 ? '去做复测题' : '去做新题' }}{{ locationText(record.target) }}
    </NuxtLink>
  </div>
</template>

<style scoped>
.follow-up { width: 100%; min-width: 0; font-size: 13px; color: #52617b; }
.history { display: flex; flex-wrap: wrap; gap: 4px 16px; line-height: 1.8; }
.history a { color: #4149ad; text-decoration: underline; text-underline-offset: 3px; }
.follow-up p { color: inherit; margin-top: 4px; font-size: inherit; }
.button { margin-top: 8px; max-width: 100%; }
@media (max-width: 600px) {
  .history { align-items: start; flex-direction: column; line-height: 2; }
  .button { min-height: 44px; }
}
</style>
