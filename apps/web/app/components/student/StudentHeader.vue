<template>
  <header class="student-header">
    <div class="student-bar">
      <NuxtLink to="/" aria-label="返回课序首页" class="student-brand"><AppBrand /></NuxtLink>
      <span class="student-role">学生端</span>
      <LogoutButton class="student-logout" />
    </div>
  </header>
</template>

<style scoped>
.student-header { background: white; border-bottom: 1px solid #e2e7f0; }
.student-brand { display: inline-flex; text-decoration: none; }
.student-bar { width: min(1060px, 100% - 40px); margin: auto; display: flex; align-items: center; min-height: 66px; gap: 16px; }
.student-role { border-left: 1px solid #dee3ee; padding-left: 16px; color: #52617b; font-size: 14px; }
.student-bar .student-logout { margin-left: auto; min-height: 38px; font-size: 13px; padding-inline: 12px; }
@media (max-width: 600px) {
  .student-bar { width: calc(100% - 28px); min-height: 58px; gap: 10px; }
  .student-role { padding-left: 10px; font-size: 13px; }
}
</style>
