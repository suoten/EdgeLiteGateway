import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// Mock 掉 API 层与空闲监听（避免真实网络请求与全局事件副作用）
vi.mock('@/api', () => ({
  authApi: {
    login: vi.fn(),
    me: vi.fn(),
    logout: vi.fn(),
  },
}))

import { authApi } from '@/api'
import { useAuthStore } from '@/stores/auth'

const mockedLogin = vi.mocked(authApi.login)
const mockedMe = vi.mocked(authApi.me)
const mockedLogout = vi.mocked(authApi.logout)

describe('stores/auth', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    sessionStorage.clear()
    vi.clearAllMocks()
  })

  it('登录成功: 仅存非敏感信息，token 不落 sessionStorage（LP-02）', async () => {
    const auth = useAuthStore()
    mockedLogin.mockResolvedValue({
      access_token: 'at',
      refresh_token: 'rt',
      expires_in: 1800,
      csrf_token: 'ct',
    })
    mockedMe.mockResolvedValue({ role: 'admin', must_change_password: false })

    await auth.login('admin', 'Pass123!@#')

    expect(auth.isAuthenticated).toBe(true)
    expect(auth.username).toBe('admin')
    expect(auth.isAdmin).toBe(true)
    // LP-02: token 在 HttpOnly Cookie 中，JS 不持久化；sessionStorage 无 token 键
    expect(sessionStorage.getItem('edgelite_token')).toBeNull()
    expect(sessionStorage.getItem('edgelite_refresh')).toBeNull()
    // 非敏感用户信息持久化
    expect(sessionStorage.getItem('edgelite_username')).toBe('admin')
    expect(sessionStorage.getItem('edgelite_role')).toBe('admin')
    expect(auth.role).toBe('admin')
  })

  it('登录后 fetchUserInfo 401 → 清理本地状态', async () => {
    const auth = useAuthStore()
    mockedLogin.mockResolvedValue({
      access_token: 'at',
      refresh_token: 'rt',
      expires_in: 1800,
      csrf_token: '',
    })
    mockedMe.mockResolvedValueOnce({ role: 'admin', must_change_password: false })
    await auth.login('admin', 'x')

    // 模拟会话过期: /me 返回 401
    const err = Object.assign(new Error('Unauthorized'), { response: { status: 401 } })
    mockedMe.mockRejectedValueOnce(err)
    await auth.fetchUserInfo()

    expect(auth.isAuthenticated).toBe(false)
    expect(auth.username).toBe('')
    expect(auth.role).toBe('')
    expect(sessionStorage.getItem('edgelite_username')).toBeNull()
  })

  it('登出调用后端并清空本地状态', async () => {
    const auth = useAuthStore()
    mockedLogin.mockResolvedValue({
      access_token: 'at',
      refresh_token: 'rt',
      expires_in: 1800,
      csrf_token: '',
    })
    mockedMe.mockResolvedValue({ role: 'viewer', must_change_password: false })
    await auth.login('op', 'x')
    mockedLogout.mockResolvedValue(undefined)

    await auth.logout()

    expect(mockedLogout).toHaveBeenCalled()
    expect(auth.isAuthenticated).toBe(false)
    expect(auth.username).toBe('')
    expect(auth.role).toBe('')
  })

  it('非 401 的 fetchUserInfo 错误向上抛出并保留 role（后端抖动不踢人）', async () => {
    const auth = useAuthStore()
    auth.role = 'admin'
    const err = Object.assign(new Error('Service Unavailable'), { response: { status: 503 } })
    mockedMe.mockRejectedValueOnce(err)
    await expect(auth.fetchUserInfo()).rejects.toThrow('Service Unavailable')
    expect(auth.role).toBe('admin') // 保留角色避免误登出
  })
})
