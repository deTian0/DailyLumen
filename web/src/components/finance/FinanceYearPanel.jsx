import { useMemo, useState } from 'react'
import { api } from '../../lib/api'
import { useAsync } from '../../lib/useAsync'
import { useTheme } from '../../lib/ThemeContext'
import { Card, ErrorBox, Loading } from '../Common.jsx'
import { EChart } from '../EChart.jsx'

export default function FinanceYearPanel({ defaultYear }) {
  const { theme } = useTheme()
  const [year, setYear] = useState(defaultYear || new Date().getFullYear())
  const data = useAsync((signal) => api.financeYear(year, { signal }), [year])
  const availableYears = data.data?.available_years || [year]

  const barOption = useMemo(() => {
    const months = data.data?.months || []
    if (!months.length || !data.data?.available) return null
    const isDark = theme === 'dark'
    const axisColor = isDark ? '#b8c4d0' : '#4a5568'
    return {
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis' },
      legend: { textStyle: { color: axisColor } },
      grid: { left: 52, right: 16, top: 32, bottom: 26 },
      xAxis: {
        type: 'category',
        data: months.map((m) => m.month.slice(5)),
        axisLabel: { color: axisColor },
      },
      yAxis: { type: 'value', axisLabel: { color: axisColor } },
      series: [
        { name: '收入', type: 'bar', data: months.map((m) => m.income) },
        { name: '支出', type: 'bar', data: months.map((m) => m.expense) },
      ],
    }
  }, [data.data, theme])

  return (
    <Card
      title="年度账单与订阅断舍离"
      meta={data.data?.available ? `${year} 年 · ${data.data.txn_count} 笔流水` : `${year} 年`}
      actions={(
        <select value={year} onChange={(e) => setYear(Number(e.target.value))} aria-label="账单年份">
          {Array.from(new Set([year, ...availableYears])).sort((a, b) => b - a).map((y) => (
            <option key={y} value={y}>{y} 年</option>
          ))}
        </select>
      )}
    >
      {data.error ? <ErrorBox error={data.error} onRetry={data.reload} />
        : !data.data ? <Loading label="正在汇总年度账单…" />
        : !data.data.available ? (
          <p className="muted">{year} 年暂无财务流水。</p>
        ) : (
          <>
            <p className="hint" style={{ marginBottom: 8 }}>
              收入 ¥{Number(data.data.income_total).toLocaleString()} ·
              支出 ¥{Number(data.data.expense_total).toLocaleString()} ·
              结余 ¥{Number(data.data.net_saving).toLocaleString()}
              {data.data.saving_rate != null ? `（储蓄率 ${data.data.saving_rate}%）` : ''} ·
              订阅/会员 ¥{Number(data.data.subscriptions_total).toLocaleString()} ·
              小额(&lt;¥20) {data.data.small_freq_count} 笔 / ¥{Number(data.data.small_freq_total).toLocaleString()}
            </p>
            {barOption && (
              <div className="chart-well" style={{ minHeight: 240, marginBottom: 14 }}>
                <EChart option={barOption} kind="finance-year" ariaLabel="年度12个月收支图" />
              </div>
            )}
            {(data.data.subscriptions || []).length > 0 && (
              <div className="md-table">
                <table>
                  <thead>
                    <tr>
                      <th>订阅 / 会员</th><th>分类</th><th>次数</th><th>年总金额</th><th>最近扣款</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.data.subscriptions.slice(0, 20).map((s) => (
                      <tr key={`${s.name}-${s.cat}`}>
                        <th scope="row">{s.name}</th>
                        <td>{s.cat}</td>
                        <td>{s.count}</td>
                        <td>¥{Number(s.total).toLocaleString()}</td>
                        <td>{s.last_date}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
    </Card>
  )
}
