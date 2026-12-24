import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import Analytics from './Analytics'

vi.mock('../lib/ThemeContext', () => ({
  useTheme: () => ({ theme: 'light' }),
}))

vi.mock('../components/EChart', () => ({
  EChart: () => <div data-testid="echart" />,
}))

vi.mock('../lib/api', () => ({
  api: {
    stats: vi.fn(async () => ({ days: 1, latest_date: '2099-01-01', tracks: 0, habit_logs: 0, history_gap_days: 0, history_gaps: [], db_size_kb: 1, schema_version: 15, scores: { dims: {} } })),
    life: vi.fn(async () => ({ data: { pairs: [], disclaimer: '相关≠因果' } })),
    phoneStructure: vi.fn(async () => ({
      start: '2099-01-01',
      end: '2099-01-30',
      categories: [{ category: '社交', minutes: 90, share_pct: 50 }],
      top_apps: [{ app_name: '微信', minutes: 90 }],
      correlate_sleep: { label: '应用合计 ↔ 睡眠', n: 2, sufficient: false, min_samples: 10 },
      reading_vs_learn: {
        reading_category_minutes: 50,
        learn_h_sum: 2,
        note: '阅读类为手机 app_usage 分类合计；本块只展示，不改评分口径。',
      },
    })),
    chartJson: vi.fn(async () => ({
      dates: ['2099-01-01'],
      series: [{ key: 'health_score', name: '健康', values: [80], unit: '', type: 'line' }],
    })),
    levers: vi.fn(async () => ({ top_levers: [], note: '相关≠因果' })),
    financeDiet: vi.fn(async () => ({ available: false, note: '暂无数据' })),
    financeYear: vi.fn(async () => ({ available: false, available_years: [] })),
    financeNetworth: vi.fn(async () => ({ available: false, items: [] })),
    chartPath: () => '/x',
    blobUrl: vi.fn(),
  },
  errText: (e) => String(e?.message || e),
}))

describe('Analytics phone structure', () => {
  it('展示类别图与 Top 应用', async () => {
    render(<Analytics toast={() => {}} />)
    expect(await screen.findByText('手机使用结构')).toBeTruthy()
    expect(await screen.findByText('微信')).toBeTruthy()
    expect(screen.getByText(/样本不足/)).toBeTruthy()
    expect(await screen.findByTestId('reading-vs-learn')).toBeTruthy()
    expect(screen.getByText(/不改评分口径/)).toBeTruthy()
  })
})
