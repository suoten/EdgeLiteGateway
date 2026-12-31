import { beforeEach, describe, expect, it } from 'vitest'
import { getLocale, getAvailableLocales, initLocale, setLocale, setupLocale, t } from '@/i18n'

describe('i18n 核心', () => {
  beforeEach(() => {
    localStorage.clear()
    // 重新装配最小语言包（模块级状态在测试间共享）
    setupLocale('zh-CN', {
      login: { submit: '登录', rateLimited: '请求过于频繁' },
      common: { confirm: '确认' },
    })
    setupLocale('en-US', {
      login: { submit: 'Sign in' },
    })
    setLocale('zh-CN')
  })

  it('t 按点路径取值', () => {
    expect(t('login.submit')).toBe('登录')
    expect(t('common.confirm')).toBe('确认')
  })

  it('t 缺失键回退到 en-US', () => {
    expect(t('login.rateLimited')).toBe('请求过于频繁') // zh 有
    // zh 缺失 common.extra，en 也缺失 → 返回 key 本身
    expect(t('common.missing')).toBe('common.missing')
  })

  it('t 支持默认值参数', () => {
    expect(t('common.not.exists', '默认文案')).toBe('默认文案')
  })

  it('t 支持插值参数', () => {
    setupLocale('zh-CN', { greet: { hello: '你好，{name}' } })
    expect(t('greet.hello', { name: '边缘网关' })).toBe('你好，边缘网关')
  })

  it('未知语言被 setLocale 拒绝', () => {
    setLocale('fr-FR')
    expect(getLocale()).toBe('zh-CN')
    expect(localStorage.getItem('edgelite_locale')).not.toBe('fr-FR')
  })

  it('setLocale 切换并持久化', () => {
    setLocale('en-US')
    expect(getLocale()).toBe('en-US')
    expect(localStorage.getItem('edgelite_locale')).toBe('en-US')
    expect(t('login.submit')).toBe('Sign in')
  })

  it('initLocale 恢复已保存语言', () => {
    setLocale('zh-CN')
    // 模拟已有偏好（setLocale('zh-CN') 会写入 localStorage，须在其后设置）
    localStorage.setItem('edgelite_locale', 'en-US')
    initLocale()
    expect(getLocale()).toBe('en-US')
  })

  it('懒加载语言包就绪后 setupLocale 自动应用保存的偏好', () => {
    // FE-01: en-US 为异步 chunk，加载完成时 setupLocale 应应用 localStorage 偏好
    setLocale('zh-CN')
    // 模拟用户此前保存过 en-US 偏好（须在 setLocale 之后设置，避免被覆盖）
    localStorage.setItem('edgelite_locale', 'en-US')
    // 模拟懒加载完成后再注册（setupLocale 内部检查 saved 偏好）
    setupLocale('en-US', { login: { submit: 'Sign in' } })
    expect(getLocale()).toBe('en-US')
  })

  it('getAvailableLocales 返回已装配语言', () => {
    expect(getAvailableLocales()).toContain('zh-CN')
    expect(getAvailableLocales()).toContain('en-US')
  })
})
