<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { fetchClassResults } from '../../lib/class-results'
import { variantQuestion, variantResultsLink, type VariantQuestion, type VariantSource } from '../../lib/teacher-ai-variant'
import LogoutButton from '../LogoutButton.vue'
import TeacherWorkbenchNav from './TeacherWorkbenchNav.vue'
import TeacherAiGenerationForm from './TeacherAiGenerationForm.vue'

const props = defineProps<{ source?: VariantSource | 'invalid' | null }>()
const question = ref<VariantQuestion>()
const sourceError = ref(props.source === 'invalid' ? '原题链接不完整或已失效，请从班级成绩重新进入。' : '')
onMounted(async () => {
  const source = props.source
  if (!source || source === 'invalid') return
  try {
    const results = await fetchClassResults($fetch, source.assignment_id)
    const current = variantQuestion(results, source)
    if (!current) {
      sourceError.value = '当前题目不符合变式条件，请返回班级成绩选择有已复核错答的 M1、M2、E1 或 E4 题。'
      return
    }
    question.value = current
  } catch {
    sourceError.value = '暂时无法读取原题，请确认作业已发布且你有查看权限。'
  }
})
</script>

<template>
  <main class="teacher-workbench">
    <aside class="teacher-workbench__sidebar">
      <NuxtLink class="teacher-brand" to="/teacher"><AppBrand /></NuxtLink>
      <p class="teacher-brand__role">教师工作区</p>
      <TeacherWorkbenchNav active-module="ai_questions" />
    </aside>

    <section class="teacher-workbench__content">
      <div class="shell teacher-page">
        <header class="teacher-topbar">
          <NuxtLink v-if="source && source !== 'invalid'" class="teacher-topbar__back"
            :to="variantResultsLink(source)" aria-label="返回班级成绩">← 返回班级成绩</NuxtLink>
          <NuxtLink v-else class="teacher-topbar__back" to="/teacher/ai-questions">← 返回 AI 出题审核</NuxtLink>
          <LogoutButton />
        </header>
        <p v-if="sourceError" class="notice" role="alert">{{ sourceError }}</p>
        <p v-else-if="source && !question" class="notice" role="status">正在确认原题和复核状态…</p>
        <TeacherAiGenerationForm v-else :variant="question" />
      </div>
    </section>
  </main>
</template>
