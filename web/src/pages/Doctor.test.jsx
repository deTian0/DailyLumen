import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { CompletenessView, DoctorCards } from './Doctor'

const sample = {
  healthy: false,
  conclusion: '存在待处理项，见上方标记',
  items: [
    {
      id: 'rows', title: '复盘记录', status: 'crit', count: 0,
      summary: '0 条', advice: '库为空：先 ingest 标准复盘 md', affects_health: true,
    },
    {
      id: 'freshness', title: '新鲜度', status: 'warn', count: 5,
      summary: '最新 2026-09-01（距今 5 天）', advice: '建议补录最近复盘', affects_health: false,
    },
    {
      id: 'schema', title: 'schema 版本', status: 'ok', count: 11,
      summary: 'v11', advice: null, affects_health: true,
    },
    {
      id: 'habit_freshness', title: '习惯鲜度', status: 'warn', count: 11,
      summary: 'habit_logs 落后 11 天', advice: '建议同步',
      affects_health: false,
    },
  ],
}

describe('DoctorCards', () => {
  it('渲染分项卡片与状态点短标签', () => {
    render(<DoctorCards summary={sample} />)
    expect(screen.getByRole('list', { name: '体检分项' })).toBeTruthy()
    expect(screen.getByText('复盘记录')).toBeTruthy()
    expect(screen.getByText('新鲜度')).toBeTruthy()
    expect(screen.getByText('schema 版本')).toBeTruthy()
    const crit = document.querySelector('[data-id="rows"]')
    expect(crit?.getAttribute('data-status')).toBe('crit')
    expect(crit?.querySelector('.status-crit')).toBeTruthy()
    expect(crit?.textContent).toContain('异常')
    expect(crit?.textContent).toContain('库为空')
    expect(document.querySelector('[data-id="schema"] .status-ok')?.textContent).toContain('正常')
  })

  it('习惯鲜度异常时给出去同步预览的深链（不自动 apply）', () => {
    render(<DoctorCards summary={sample} />)
    const link = screen.getByRole('link', { name: /去习惯同步预览/ })
    expect(link.getAttribute('href')).toBe('#/life?tab=habits&focus=habits-sync')
  })

  it('原文折叠由页面 details 承担（卡片不含全文）', () => {
    const { container } = render(
      <>
        <DoctorCards summary={sample} />
        <details className="doctor-raw">
          <summary>查看原文</summary>
          <pre>假原文</pre>
        </details>
      </>,
    )
    expect(container.querySelector('details.doctor-raw')).toBeTruthy()
    expect(screen.getByText('查看原文')).toBeTruthy()
  })

  it('近14天指标来源异常时给出补录深链', () => {
    const withDc = {
      ...sample,
      items: [
        ...sample.items,
        {
          id: 'data_completeness', title: '近14天指标来源', status: 'warn',
          count: 3, summary: '睡眠缺 3 日', advice: '补录', affects_health: false,
        },
      ],
    }
    render(<DoctorCards summary={withDc} />)
    const link = screen.getByRole('link', { name: /去读图 \/ 导入补录/ })
    expect(link.getAttribute('href')).toBe('#/reports?tab=ctx')
  })
})

describe('CompletenessView', () => {
  it('列出指标覆盖与补录入口', () => {
    render(
      <CompletenessView
        data={{
          start: '2099-01-01',
          end: '2099-01-14',
          days: 14,
          brief_line: '数据完整性（近 14 天）: 睡眠缺 2 日',
          total_missing: 2,
          cta: '#/reports?tab=ctx',
          cta_label: '去读图 / 导入补录',
          metrics: [{
            field: 'sleep_h',
            label: '睡眠',
            covered: 12,
            missing_count: 2,
            missing_days: ['2099-01-02', '2099-01-03'],
            present_days: [{ date: '2099-01-01', source_kind: 'manual', has_value: true }],
          }],
        }}
      />,
    )
    expect(screen.getByText(/近14天客观指标/)).toBeTruthy()
    expect(document.querySelector('li.task.task-nodot')).toBeTruthy()
    expect(screen.getByText('睡眠')).toBeTruthy()
    expect(screen.getByText(/手填/)).toBeTruthy()
    expect(screen.getByRole('link', { name: /去读图 \/ 导入补录/ })).toBeTruthy()
  })
})
