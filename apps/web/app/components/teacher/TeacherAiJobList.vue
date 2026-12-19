<script setup lang="ts">
import type { TeacherAiGenerationJob } from '../../lib/teacher-ai-review'
import { variantQualityIssues } from '../../lib/teacher-ai-review-presentation'
import { variantResultsLink } from '../../lib/teacher-ai-variant'
import { ArrowUpRight } from '@lucide/vue'

const failureSummaryLabels: Record<string, string> = {
  objective_revision_mismatch: '课程目标与生成计划不一致',
  question_type_mismatch: '题型与生成计划不一致',
  difficulty_out_of_tolerance: '难度偏离目标范围',
  policy_rule_invalid: '评分规则不符合平台要求',
  unexpected_candidate_ordinal: '返回了计划外的候选题',
  variant_source_duplicate: '生成结果与原题重复，请调整要求后重新生成',
}

const schemaKeywordLabels: Record<string, string> = {
  required: '缺少必填字段',
  additionalProperties: '包含不允许字段',
  type: '字段类型不正确',
  schema: '规则结构不符合要求',
}

defineProps<{
  jobs: TeacherAiGenerationJob[]
  selectedJobId?: string | null
}>()

const emit = defineEmits<{
  'select-job': [jobId: string]
}>()
</script>

<template>
  <section aria-label="AI 出题批次">
    <ul>
      <li v-for="job in jobs" :key="job.id">
        <button
          :aria-current="selectedJobId === job.id ? 'true' : undefined"
          :data-testid="`generation-job-${job.id}`"
          type="button"
          @click="emit('select-job', job.id)"
        >
          <span>{{ job.variant_source ? '变式批次' : '批次' }} {{ job.subject || job.id }}</span>
          <span>状态：{{ job.status }}</span>
          <span>成功 {{ job.succeeded_count ?? 0 }}</span>
          <span>失败 {{ job.failed_count ?? 0 }}</span>
          <span v-for="code in job.failure_summary ?? []" :key="code">
            原因：{{ variantQualityIssues.get(code)?.reason ?? failureSummaryLabels[code] ?? '未通过生成校验' }}
          </span>
          <span v-for="detail in job.failure_details ?? []" :key="`${detail.path}:${detail.keyword}`">
            规则：{{ detail.path }} · {{ schemaKeywordLabels[detail.keyword] ?? '规则结构不符合要求' }}
          </span>
        </button>
        <NuxtLink v-if="job.variant_source" :to="variantResultsLink(job.variant_source)" class="source-link">
          查看来源原题<ArrowUpRight :size="15" aria-hidden="true" />
        </NuxtLink>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.source-link {display:inline-flex;align-items:center;gap:4px;color:var(--accent);font-size:13px;font-weight:600;padding:8px 0}
.source-link:hover {text-decoration:underline}
@media (max-width:760px){.source-link {min-height:42px}}
</style>
