import { describe, expect, it } from 'vitest'
import { formatDate, formatDateTime, formatRelativeTime } from '@/utils/datetime'

describe('utils/datetime', () => {
  describe('formatDateTime', () => {
    it('空输入返回占位符', () => {
      expect(formatDateTime(null)).toBe('-')
      expect(formatDateTime(undefined)).toBe('-')
      expect(formatDateTime('')).toBe('-')
    })

    it('epoch 毫秒格式化为本地时间', () => {
      // UTC 2024-01-15 06:30:25
      const ts = Date.UTC(2024, 0, 15, 6, 30, 25)
      const out = formatDateTime(ts)
      // 本地时区格式化，只断言结构而不硬编码时区
      expect(out).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
      const d = new Date(ts)
      expect(out).toBe(
        `${d.getFullYear()}-01-15 ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:25`,
      )
    })

    it('非法输入返回占位符', () => {
      expect(formatDateTime('not-a-date')).toBe('-')
      expect(formatDateTime(NaN)).toBe('-')
    })
  })

  describe('formatDate', () => {
    it('仅返回日期部分', () => {
      const ts = new Date(2024, 2, 5, 10, 0, 0).getTime()
      expect(formatDate(ts)).toBe('2024-03-05')
    })

    it('空输入返回占位符', () => {
      expect(formatDate(null)).toBe('-')
    })
  })

  describe('formatRelativeTime', () => {
    it('秒级', () => {
      const now = Date.now()
      expect(formatRelativeTime(now - 5_000)).toMatch(/^\d+s ago$/)
    })

    it('分钟/小时/天级', () => {
      const now = Date.now()
      expect(formatRelativeTime(now - 3 * 60_000)).toBe('3m ago')
      expect(formatRelativeTime(now - 2 * 3_600_000)).toBe('2h ago')
      expect(formatRelativeTime(now - 5 * 86_400_000)).toBe('5d ago')
    })

    it('空输入返回占位符', () => {
      expect(formatRelativeTime(null)).toBe('-')
    })
  })
})
