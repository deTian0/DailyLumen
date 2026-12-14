import { describe, expect, it } from 'vitest'
import { VALIDATION_LEVELS, validationMeta } from './validationLabels'

describe('validationLabels', () => {
  it('提供 ok/warn/reject 文案与配色', () => {
    expect(VALIDATION_LEVELS.ok.label).toBe('通过')
    expect(VALIDATION_LEVELS.warn.label).toBe('需确认')
    expect(VALIDATION_LEVELS.reject.label).toBe('拒绝入库')
    for (const m of Object.values(VALIDATION_LEVELS)) {
      expect(m.color).toMatch(/^#/)
      expect(m.bg).toMatch(/^#/)
    }
  })

  it('未知 level 有兜底', () => {
    expect(validationMeta('weird').label).toBe('weird')
  })
})
