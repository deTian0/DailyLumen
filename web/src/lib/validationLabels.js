// 校验分级文案与配色（WCAG AA：对比度 ≥ 4.5:1 于浅/深底）

export const VALIDATION_LEVELS = Object.freeze({
  ok: {
    id: 'ok',
    label: '通过',
    short: 'OK',
    // 深绿字 + 浅绿底（文字本身对比足够）
    color: '#0b6b3a',
    bg: '#d8f3e3',
    border: '#1f9d57',
  },
  warn: {
    id: 'warn',
    label: '需确认',
    short: '警告',
    color: '#7a4d00',
    bg: '#ffe8b3',
    border: '#c47f00',
  },
  reject: {
    id: 'reject',
    label: '拒绝入库',
    short: '拒绝',
    color: '#8b1a1a',
    bg: '#f8d4d4',
    border: '#c62828',
  },
})

export function validationMeta(level) {
  const key = String(level || '').toLowerCase()
  return VALIDATION_LEVELS[key] || {
    id: key || 'unknown',
    label: key || '未知',
    short: key || '?',
    color: '#333',
    bg: '#eee',
    border: '#999',
  }
}

export function findingLevel(finding) {
  return validationMeta(finding?.level)
}
