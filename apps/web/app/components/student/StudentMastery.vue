<script setup lang="ts">
import { ref } from 'vue'
import { studentSubject, type KnowledgeMastery, type PracticeFollowUp } from '../../lib/student-api'
import StudentFollowUp from './StudentFollowUp.vue'

defineProps<{ records: KnowledgeMastery[] }>()
const expanded = ref(false)
const labels = { weak: '优先巩固', developing: '巩固中', secure: '掌握较稳', insufficient: '暂不估算' }

const evidence = { limited: '证据有限', moderate: '证据适中', strong: '证据较充分' }

function isV3(record: KnowledgeMastery) {
  return record.model_version === 'practice-mastery-v3'
}

function hasFollowUp(record: KnowledgeMastery): record is KnowledgeMastery & { follow_up: PracticeFollowUp } {
  return record.follow_up?.version === 'practice-follow-up-v1'
}

function hasEstimate(record: KnowledgeMastery) {
  return (record.model_version === 'practice-mastery-v2' || isV3(record)) && record.attempt_count >= 3
    && (record.evidence_level === 'moderate' || record.evidence_level === 'strong')
    && record.level !== 'insufficient'
    && typeof record.mastery_percent === 'number' && record.mastery_percent >= 0 && record.mastery_percent <= 100
}
</script>

<template>
  <div class="card mastery">
    <h3>知识点掌握度</h3>
    <p>只统计老师已复核并公布的作答，近期记录权重更高。题量少或记录较久时暂不显示百分比。</p>
    <details>
      <summary>掌握度如何估算？</summary>
      <p>同一班级和学科下，每个知识点单独估算。同一道题只计最近一次，试做不计入。</p>
      <p>数学记录每过 45 天、英语记录每过 30 天，权重减半。做过的题少于 3 道，或证据量不足今天首次作答的 2 道题时，暂不估算。</p>
      <p v-if="records.some(isV3)">订正后的得分按老师公布的分数计算。判断证据是否充分时，订正题只算首次作答的一半。</p>
      <p>近期有效记录越多、表现越稳定，证据越充分。即使证据充分，也可能需要优先巩固。</p>
      <p v-if="records.some(hasFollowUp)">
        错题反馈公布后，新题和复测只看同一知识点下已公布的首次作答。新题满分公布后，至少间隔 14 天才计为复测，间隔按首次打开下一份新题作业的时间计算。
      </p>
    </details>
    <ul>
      <li v-for="(record, index) in expanded ? records : records.slice(0, 3)" :key="index">
        <div>
          <strong>{{ record.knowledge_point }}</strong>
          <span class="evidence">{{ hasEstimate(record) ? evidence[record.evidence_level] : evidence.limited }}</span>
          <p>
            {{ record.class_name }} · {{ studentSubject(record.subject) }} · {{ record.attempt_count }} 题<template
              v-if="isV3(record) && record.correction_count != null"
            >（其中 {{ record.correction_count }} 题为订正）</template> ·
            {{ record.days_since_last ? record.days_since_last + ' 天前' : '今天' }}作答
          </p>
        </div>
        <div class="status">
          <template v-if="hasEstimate(record)">
            <span v-if="record.review_due || (isV3(record) && record.review_in_days === 0)" class="tag warn">该复习了</span>
            <span v-else-if="isV3(record) && record.review_in_days && record.review_in_days > 0" class="tag neutral">
              {{ record.review_in_days }} 天后复习
            </span>
            <span>{{ labels[record.level] }}</span>
            <strong>{{ record.mastery_percent }}%</strong>
          </template>
          <span v-else>{{ labels.insufficient }}</span>
        </div>
        <StudentFollowUp v-if="hasFollowUp(record)" :record="record.follow_up" />
      </li>
    </ul>
    <button v-if="records.length > 3" class="button secondary compact" type="button"
      :aria-expanded="expanded" @click="expanded = !expanded"
    >{{ expanded ? '收起' : '查看全部 ' + records.length + ' 个知识点' }}</button>
  </div>
</template>

<style scoped>
.mastery { margin: 12px 0 20px; overflow-wrap: anywhere; }
h3 { font-size: 16px; }
p { font-size: 13px; line-height: 1.65; color: #52617b; margin-top: 4px; }
details { margin-top: 8px; font-size: 13px; }
summary { cursor: pointer; color: #4149ad; font-weight: 600; width: fit-content; }
.evidence { display: inline-block; margin-left: 10px; font-size: 13px; color: #52617b; }
ul { list-style: none; padding: 0; margin: 12px 0 0; }
li, .status { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
li { justify-content: space-between; padding: 12px 0; border-top: 1px solid #e5e9f3; font-size: 15px; }
li:last-child { padding-bottom: 0; }
.status { color: #52617b; font-size: 14px; }
.status strong { color: var(--ink); font-variant-numeric: tabular-nums; font-size: 17px; }
button { margin-top: 14px; }
@media (max-width: 600px) {
  li { align-items: start; flex-direction: column; }
  .button { min-height: 44px; }
}
</style>
