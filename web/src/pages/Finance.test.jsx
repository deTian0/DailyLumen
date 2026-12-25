import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import Finance from './Finance'
import { invalidateAsyncCache } from '../lib/useAsync'

const mockApi = vi.hoisted(() => ({
  financeMonths: vi.fn(),
  financeMonthly: vi.fn(),
  financeTrend: vi.fn(),
  financeTransactions: vi.fn(),
  financeSnapshots: vi.fn(),
  financeBudgets: vi.fn(),
  financeImportPreview: vi.fn(),
  financeImportConfirm: vi.fn(),
  financeSaveSnapshots: vi.fn(),
  financeSaveBudgets: vi.fn(),
  financeSaveOverride: vi.fn(),
  financeNetworth: vi.fn(async () => ({ available: false, items: [] })),
  financeYear: vi.fn(async () => ({ available: false, available_years: [] })),
  financeCoachPrompt: vi.fn(async () => ({ month: '2026-12', markdown: '' })),
}))

vi.mock('../lib/api', () => ({
  api: mockApi,
  errText: (e) => e?.message || 'err',
}))

vi.mock('../components/EChart.jsx', () => ({
  EChart: ({ ariaLabel }) => <div data-testid="echart" aria-label={ariaLabel} />,
}))

vi.mock('../lib/ThemeContext.jsx', () => ({
  useTheme: () => ({ theme: 'light' }),
}))

const sampleMonthly = {
  month: '2026-12',
  summary: {
    month: '2026-12',
    days_in_month: 31,
    income_total: 10000,
    expense_total: 6000,
    net_saving: 4000,
    saving_rate: 40.0,
    total_budget: 8000,
    budget_total_used_pct: 75.0,
    by_nature: {
      刚性: { amount: 4000, pct: 66.7 },
      弹性: { amount: 1000, pct: 16.7 },
      自我投资: { amount: 1000, pct: 16.7 },
    },
    by_cat1: [
      { cat1: '居家物业', amount: 3000, pct: 50, budget: 3500, budget_used_pct: 85.7 },
      { cat1: '休闲娱乐', amount: 1000, pct: 16.7, budget: null, budget_used_pct: null },
    ],
    top_expenses: [
      { date: '2026-12-03', cat1: '居家物业', cat2: '房租', account: '招商银行', amount: 3000, note: '房租' },
    ],
    daily_food_avg: 40,
    small_freq_count: 10,
    small_freq_total: 120,
    credit_ratio: { count: 5, total: 1000, count_pct: 50, amount_pct: 16.7 },
    active_days: 20,
    completeness_pct: 64.5,
    mom_diff: { prev_month: '2026-11', income_diff: 500, expense_diff: -200 },
    drift_alerts: [{ cat1: '休闲娱乐', amount: 1000, median_6m: 500, ratio: 2.0, diff: 500 }],
    net_worth: { net_worth: 38000, total_asset: 39000, total_debt: 1000, liquid_asset: 20000, emergency_months: 3.3 },
  },
  cross: {
    available: true,
    late_night: { count: 2, total: 150, days: 2, avg_sleep_h: 6.2 },
    mood_spend: { available: true, median_score: 6.5, low_days: 5, low_day_flex_avg: 80, high_days: 6, high_day_flex_avg: 40 },
    roi: { learn_spend: 500, learn_minutes: 600, learn_cost_per_hour: 50, fitness_spend: 500, training_count: 10, cost_per_session: 50 },
  },
  markdown: '# 2026-12 月度财务复盘报告\n\n测试正文',
}

beforeEach(() => {
  invalidateAsyncCache()
  vi.clearAllMocks()
  window.location.hash = '#/finance'
  mockApi.financeTrend.mockResolvedValue({ items: [{ month: '2026-12', income: 10000, expense: 6000, saving_rate: 40 }] })
  mockApi.financeTransactions.mockResolvedValue({ total: 0, limit: 50, offset: 0, items: [] })
  mockApi.financeSnapshots.mockResolvedValue({ month: '2026-12', items: [], net_worth: null })
  mockApi.financeBudgets.mockResolvedValue({ month: '2026-12', effective: {}, default_budgets: {}, month_budgets: {} })
})

describe('Finance page', () => {
  it('无数据时渲染空状态提示', async () => {
    mockApi.financeMonths.mockResolvedValue({ months: [], latest: null, imports: [] })
    render(<Finance health={{ readonly: true }} toast={vi.fn()} />)
    expect(await screen.findByText(/库中暂无财务流水数据/)).toBeTruthy()
    expect(screen.getByRole('button', { name: '前往导入账本' })).toBeTruthy()
  })

  it('正常数据下渲染 KPI 卡片、漂移预警、交叉洞察并可切换 Tab', async () => {
    mockApi.financeMonths.mockResolvedValue({ months: ['2026-12'], latest: '2026-12', imports: [] })
    mockApi.financeMonthly.mockResolvedValue(sampleMonthly)
    render(<Finance health={{ readonly: false }} toast={vi.fn()} />)

    expect(await screen.findByText('财务看板')).toBeTruthy()
    expect(await screen.findByText(/类别漂移预警/)).toBeTruthy()
    expect(screen.getByText(/低分日日均/)).toBeTruthy()
    expect(screen.getAllByTestId('echart').length).toBeGreaterThanOrEqual(2)

    fireEvent.click(screen.getByRole('tab', { name: '流水明细' }))
    expect(await screen.findByPlaceholderText(/搜索备注/)).toBeTruthy()

    fireEvent.click(screen.getByRole('tab', { name: '净资产与预算' }))
    expect(await screen.findByText(/月度预算设置/)).toBeTruthy()

    fireEvent.click(screen.getByRole('tab', { name: '月报全文' }))
    expect(await screen.findByText(/测试正文/)).toBeTruthy()
  })

  it('只读模式下显示只读提示', async () => {
    mockApi.financeMonths.mockResolvedValue({ months: ['2026-12'], latest: '2026-12', imports: [] })
    mockApi.financeMonthly.mockResolvedValue(sampleMonthly)
    render(<Finance health={{ readonly: true }} toast={vi.fn()} />)
    await screen.findByText('财务看板')
    fireEvent.click(screen.getByRole('tab', { name: '导入更新' }))
    expect(await screen.findByText(/当前为只读模式/)).toBeTruthy()
  })

  it('支持导入预览与写模式确认写入', async () => {
    mockApi.financeMonths.mockResolvedValue({ months: ['2026-12'], latest: '2026-12', imports: [] })
    mockApi.financeMonthly.mockResolvedValue(sampleMonthly)
    mockApi.financeImportPreview.mockResolvedValue({
      file_name: 'demo.xlsx',
      date_range: ['2026-12-01', '2026-12-24'],
      total_rows: 10,
      to_insert: 3,
      to_delete: 0,
      unchanged: 7,
      overrides_preserved: 1,
      already_imported: false,
      by_type: { expense: { count: 10, amount: 500 } },
      preview_token: 'tok-123',
    })
    mockApi.financeImportConfirm.mockResolvedValue({ status: 'ok', record_count: 10, deleted: 0 })

    render(<Finance health={{ readonly: false }} toast={vi.fn()} />)
    await screen.findByText('财务看板')
    fireEvent.click(screen.getByRole('tab', { name: '导入更新' }))
    const input = await screen.findByLabelText('选择随手记 .xlsx 文件')
    const file = new File(['dummy'], 'demo.xlsx', { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })
    fireEvent.change(input, { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: '预览导入' }))

    expect(await screen.findByText('demo.xlsx')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '确认写入数据库' }))
    await waitFor(() => expect(mockApi.financeImportConfirm).toHaveBeenCalledWith({ preview_token: 'tok-123', force: false }))
  })
})
