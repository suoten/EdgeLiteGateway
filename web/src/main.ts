import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import { setupLocale, initLocale } from './i18n'
import zhCN from './i18n/zh-CN'
import { useAuthStore } from './stores/auth'

// [AUDIT-FIX] 建议级-移除 window.notice.avoidance 全局 stub，避免污染 window 对象
// 浏览器扩展导致的 "notice.avoidance is not a function" 错误不应由应用代码处理

// FE-01 修复: 默认语言 zh-CN 保持同步打包（首屏渲染必需），
// en-US (8400+ 行) 改为异步按需加载——不再进入首屏 bundle，
// 仅在用户使用/切换英文时由浏览器拉取独立 chunk。
setupLocale('zh-CN', zhCN)
import('./i18n/en-US').then(({ default: enUS }) => {
  setupLocale('en-US', enUS)
})
initLocale()

// FE-01: naive-ui 改为 vite 插件按需注册（见 vite.config.ts Components/NaiveUiResolver），
// 移除 app.use(naive) 全量注册——全量注册打包全部 90+ 组件使 Tree-shaking 失效。
const app = createApp(App)
app.use(createPinia())
app.use(router)

// FIXED-ErrorBoundary: 设置 Vue 全局错误处理器，防止组件异常导致白屏
// 错误提示用 console.error 记录，避免在初始化阶段依赖 notification（可能未就绪）
app.config.errorHandler = (err, _instance, info) => {
  console.error('[Vue Error]', err, info)
}

// 捕获未处理的 Promise rejection
window.addEventListener('unhandledrejection', (event) => {
  console.error('[Unhandled Promise Rejection]', event.reason)
})

// 捕获全局错误（脚本异常、资源加载失败等）
window.addEventListener('error', (event) => {
  console.error('[Global Error]', event.message, event.error)
})

// [AUDIT-FIX] 严重级-页面刷新时强制验证后端会话，防止 sessionStorage 篡改绕过权限。
// sessionStorage 中的 edgelite_role 可被攻击者伪造，仅靠路由守卫的 !auth.role 判断无法防御。
// 此处在 mount 前对已认证会话强制调用一次后端 /me 验证，由 fetchUserInfo 内部处理 401 清理。
// FE-01 修复: 验证加 3s 超时护栏——后端抖动/无响应时不再无限阻塞 app.mount 导致首屏白屏，
// 超时后按"非 401 错误"语义保留现有 role 放行挂载（与后端临时不可达的原有降级策略一致）。
;(async () => {
  const auth = useAuthStore()
  if (auth.isAuthenticated) {
    const verify = auth.fetchUserInfo().catch(() => {
      // fetchUserInfo 内部已处理 401 清理逻辑；非 401 错误保留现有 role，避免后端抖动踢人
    })
    const timeout = new Promise<void>((resolve) => setTimeout(resolve, 3000))
    await Promise.race([verify, timeout])
  }
  app.mount('#app')
})()
