<script setup lang="ts">
import { computed } from 'vue'
import TeacherAiGenerationPage from '../../../components/teacher/TeacherAiGenerationPage.vue'
import { parseVariantQuery } from '../../../lib/teacher-ai-variant'

const route = useRoute()
const source = computed(() => parseVariantQuery(route.query))
useHead(() => ({ title: source.value ? 'AI 出变式' : '创建 AI 出题批次' }))
</script>

<template>
  <TeacherAiGenerationPage :key="JSON.stringify(source)" :source="source" />
</template>
