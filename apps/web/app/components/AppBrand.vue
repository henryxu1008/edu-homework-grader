<template>
  <span class="app-brand"><span class="brand-mark"><BookOpenCheck :size="22" :stroke-width="2.1" aria-hidden="true" /></span>课序</span>
</template>
<script setup lang="ts">
import { BookOpenCheck } from '@lucide/vue'
</script>
<style scoped>
.app-brand { display:inline-flex; align-items:center; gap:10px; color:#182039; font-size:22px; letter-spacing:.04em; font-weight:800; line-height:1; white-space:nowrap }
.brand-mark { width:36px; height:36px; display:grid; place-items:center; background:#5046e5; color:white; border-radius:11px; box-shadow:0 3px 7px #4f46e525 }
</style>
