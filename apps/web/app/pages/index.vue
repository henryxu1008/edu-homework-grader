<script setup lang="ts">
import { ArrowRight, BookOpen, ClipboardCheck, GraduationCap, ListChecks, MessagesSquare, PencilLine, School, ShieldCheck } from '@lucide/vue'
import AppBrand from '../components/AppBrand.vue'
const stages = [
  { icon: BookOpen, title: '英语与数学作业', text: '从题库挑选题目，布置到班级。' },
  { icon: PencilLine, title: '在线答题', text: '答案自动保存，恢复网络后继续同步。' },
  { icon: ClipboardCheck, title: '教师复核', text: '核对批改依据，确认后发布成绩。' },
  { icon: MessagesSquare, title: '反馈与订正', text: '逐题查看得分，遇到疑问可申请复核。' },
]
</script>
<template>
  <main class="homepage">
    <header class="home-nav">
      <NuxtLink class="home-brand" to="/"><AppBrand /><span>Edu Homework Grader</span></NuxtLink>
      <nav aria-label="官网导航">
        <a href="#platform-capabilities">平台能力</a><a href="#trust-principles">为什么可信</a>
        <NuxtLink to="/student" class="home-entry">进入学生工作台</NuxtLink>
        <NuxtLink to="/teacher" class="button primary">进入教师工作台</NuxtLink>
      </nav>
    </header>
    <section class="hero">
      <div>
        <p class="hero-sub"><GraduationCap :size="20" /> 英语与数学 · 在线作业平台</p>
        <h1>让作业、反馈与<span>教学协作</span>更清楚</h1>
        <p class="hero-detail">老师布置练习、跟进全班进度。学生随时作答，查看每一道题的得分和反馈。</p>
      </div>
      <img :src="'/study.webp'" width="500" height="330" fetchpriority="high" alt="" />
    </section>
    <section class="role-grid" aria-label="选择工作台">
      <article class="homepage__student-entry">
        <i><PencilLine /></i><div><h2>我是学生</h2><p>查看作业、继续答题和订正</p></div>
        <NuxtLink to="/student">进入学生工作台 <ArrowRight :size="17" /></NuxtLink>
      </article>
      <article class="homepage__teacher-entry">
        <i><School /></i><div><h2>我是老师</h2><p>布置作业、复核并发布成绩</p></div>
        <NuxtLink to="/teacher">进入教师工作台 <ArrowRight :size="17" /></NuxtLink>
      </article>
    </section>
    <section class="homepage__section--tinted" id="platform-capabilities">
      <h2>从作业到订正，学习过程有迹可循</h2>
      <div class="stages"><article v-for="stage in stages" :key="stage.title">
        <component :is="stage.icon" :size="22" /><h3>{{ stage.title }}</h3><p>{{ stage.text }}</p>
      </article></div>
    </section>
    <section id="trust-principles">
      <ShieldCheck :size="30"/><div><h2>AI 辅助，不替代教师判断</h2>
      <p>AI 生成的候选题需要教师审核。教师与学校能回看评分依据，学生也可以和家长一起查看已发布的反馈。</p></div>
    </section>
    <footer><ListChecks :size="20" /> 课序 <NuxtLink to="/student">进入学生工作台</NuxtLink><NuxtLink to="/teacher">进入教师工作台</NuxtLink></footer>
  </main>
</template>
<style scoped>
.homepage {width:min(1180px, 100% - 48px);margin:auto;padding-bottom:25px}
.home-nav,.home-brand,.home-nav nav,.home-nav a,footer,.role-grid article,.role-grid a,#trust-principles,.hero-sub {display:flex;align-items:center}
.home-nav {justify-content:space-between;gap:20px;min-height:88px}
.home-brand {gap:14px}
.home-brand>span+span {border-left:1px solid var(--line);padding-left:14px;color:#63708a;font-weight:550;font-size:13px}
.home-nav nav {gap:24px}
.home-nav nav a {min-height:44px;font-weight:600}
.home-nav .home-entry {color:var(--accent)}
.hero {display:grid;grid-template-columns:1.1fr 1fr;align-items:center;gap:12px;background:linear-gradient(110deg,#f2f2ff,#e3e5ff);border-radius:26px;padding:28px 3% 28px 6%;overflow:hidden}
.hero-sub {gap:8px;font-weight:650;color:var(--accent);margin:0 0 20px}
.hero h1 {max-width:7em;font-size:clamp(38px,4.3vw,62px);letter-spacing:-.045em;line-height:1.22;text-wrap:balance}
.hero h1 span {color:var(--accent)}
.hero-detail {margin:22px 0 0;font-size:16px;max-width:27em;line-height:1.85;color:#515e79}
.hero img {width:100%;height:auto;object-fit:contain;max-height:355px}
.role-grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px;margin:22px 0 54px}
.role-grid article {position:relative;gap:16px;border-radius:18px;background:white;border:1px solid var(--line);padding:26px;transition:box-shadow .18s}
.role-grid article:hover {box-shadow:0 6px 23px #20285d12}
.role-grid i {display:grid;place-items:center;width:50px;height:50px;color:var(--accent);background:#eeedff;border-radius:15px}
.homepage__student-entry i {color:#09766c;background:#dcf7ef}
.role-grid a {margin-left:auto;color:var(--accent);gap:6px;font-weight:650}
.role-grid a:after {content:'';position:absolute;inset:0}
.role-grid p,.stages p,#trust-principles p {color:var(--muted);margin:5px 0 0;line-height:1.7}
.homepage__section--tinted>h2 {font-size:24px;margin-bottom:22px}
.stages {display:grid;grid-template-columns:repeat(4,1fr);gap:16px}
.stages article {padding:20px 0;border-top:1px solid #d4d9ea}
.stages svg,#trust-principles>svg {color:var(--accent)}
.stages h3 {margin-top:12px}
#trust-principles {gap:18px;background:#ebeffa;padding:28px;border-radius:18px;margin:20px 0}
footer {gap:14px;color:var(--muted);font-size:13px}
footer a:first-of-type {margin-left:auto}
@media(max-width:1000px){.role-grid article{flex-wrap:wrap}.role-grid a{margin:0;width:100%}.home-brand>span+span{display:none}.home-nav nav{gap:15px}}
@media(max-width:780px){.home-nav nav .home-entry,.home-nav nav .button{display:none}.hero{grid-template-columns:1fr;padding:28px}.hero img{max-height:210px}.hero h1{font-size:clamp(29px,7vw,44px)}.hero-detail{font-size:14px;margin-top:12px}.role-grid,.stages{grid-template-columns:1fr}.role-grid{gap:12px;margin-bottom:32px}.homepage{width:calc(100% - 28px)}.role-grid article{padding:18px;gap:10px}.role-grid p{font-size:13px}.home-nav{gap:6px;min-height:68px}.home-nav nav{gap:10px;font-size:12px}footer{flex-wrap:wrap}#trust-principles{align-items:flex-start;padding:18px}.stages{gap:0}}
</style>
