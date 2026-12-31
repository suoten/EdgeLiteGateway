import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

// FE-01: 前端自动化测试框架（此前 4.4 万行 Vue 代码 0 测试）
// 测试环境: happy-dom（轻量 DOM 模拟）；测试文件: src/**/*.test.ts / tests/**/*.spec.ts
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  test: {
    environment: 'happy-dom',
    globals: true,
    include: ['src/**/*.test.ts', 'tests/**/*.test.ts'],
    // 避免加载真实后端/浏览器依赖
    setupFiles: [],
  },
})
