<script setup lang="ts">
import { ref } from 'vue'
import { studentSubject, type KnowledgeMastery } from '../../lib/student-api'

defineProps<{ records: KnowledgeMastery[] }>()
const expanded = ref(false)
const labels = { weak: '优先巩固', developing: '巩固中', secure: '掌握较稳', insufficient: '记录较少' }

function hasEstimate(record: KnowledgeMastery) {
  return record.attempt_count >= 3 && record.level !== 'insufficient'
    && record.mastery_percent !== null && record.mastery_percent >= 0 && record.mastery_percent <= 100
}
</script>

<template>
  <div class="card mastery">
    <h3>知识点掌握度</h3>
    <p>根据老师已复核并公布的作答估算。同一题只计最近一次，试做不计入。做满 3 道不同的题后显示百分比。</p>
    <ul>
      <li v-for="(record, index) in expanded ? records : records.slice(0, 3)" :key="index">
        <div>
          <strong>{{ record.knowledge_point }}</strong>
          <p>
            {{ record.class_name }} · {{ studentSubject(record.subject) }} · {{ record.attempt_count }} 题 ·
            {{ record.days_since_last ? record.days_since_last + ' 天前' : '今天' }}作答
          </p>
        </div>
        <div class="status">
          <template v-if="hasEstimate(record)">
            <span v-if="record.review_due" class="tag warn">该复习了</span>
            <span>{{ labels[record.level] }}</span>
            <strong>{{ record.mastery_percent }}%</strong>
          </template>
          <span v-else>{{ labels.insufficient }}</span>
        </div>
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
