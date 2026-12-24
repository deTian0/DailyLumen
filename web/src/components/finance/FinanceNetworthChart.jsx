import { useMemo } from 'react'
import { api } from '../../lib/api'
import { useAsync } from '../../lib/useAsync'
import { useTheme } from '../../lib/ThemeContext'
import { Card, ErrorBox, Loading } from '../Common.jsx'
import { EChart } from '../EChart.jsx'

export default function FinanceNetworthChart({ targetMonths = 6 }) {
  const { theme } = useTheme()
  const data = useAsync(
    (signal) => api.financeNetworth({ months: 12, target_months: targetMonths }, { signal }),
    [targetMonths],
  )

  const option = useMemo(() => {
    const items = data.data?.items || []
    if (!items.length) return null
    const isDark = theme === 'dark'
    const axisColor = isDark ? '#b8c4d0' : '#4a5568'
    const latest = data.data?.latest
    const targetAmt = latest?.emergency_target_amount
    return {
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis' },
      legend: { textStyle: { color: axisColor } },
      grid: { left: 56, right: 20, top: 36, bottom: 28 },
      xAxis: {
        type: 'category',
        data: items.map((x) => x.month),
        axisLabel: { color: axisColor },
      },
      yAxis: {
        type: 'value',
        axisLabel: { color: axisColor },
        splitLine: { lineStyle: { color: isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.06)' } },
      },
      series: [
        {
          name: '净资产 (¥)',
          type: 'line',
          smooth: true,
          data: items.map((x) => x.net_worth),
          lineStyle: { width: 2.5 },
          markLine: targetAmt != null ? {
            silent: true,
            symbol: 'none',
            lineStyle: { type: 'dashed', color: '#d97706' },
            data: [{ yAxis: targetAmt, name: `${targetMonths}个月应急金目标` }],
          } : undefined,
        },
        {
          name: '流动资产 (¥)',
          type: 'line',
          smooth: true,
          data: items.map((x) => x.liquid_asset),
          lineStyle: { type: 'dotted', width: 2 },
        },
      ],
    }
  }, [data.data, theme, targetMonths])

  if (data.error) return <Card title="净资产与应急金曲线"><ErrorBox error={data.error} onRetry={data.reload} /></Card>
  if (!data.data) return <Card title="净资产与应急金曲线"><Loading label="正在加载净资产曲线…" /></Card>
  if (!data.data.available) return null

  const latest = data.data.latest
  const emTotal = latest?.emergency_months_total ?? latest?.emergency_months
  const emRigid = latest?.emergency_months_rigid

  return (
    <Card title="净资产与应急金月度曲线" meta={`近 12 个月 · 目标 ${targetMonths} 个月`}>
      <div className="chart-well" style={{ minHeight: 260 }}>
        {option && <EChart option={option} kind="networth" ariaLabel="净资产与应急金曲线" />}
      </div>
      {latest && (
        <p className="hint">
          最新（{latest.month}）：净资产 ¥{Number(latest.net_worth).toLocaleString()} ·
          流动资产 ¥{Number(latest.liquid_asset).toLocaleString()} ·
          应急金（总支出口径）<strong>{emTotal ?? '—'} 个月</strong> /
          （刚性支出口径）<strong>{emRigid ?? '—'} 个月</strong>
          {latest.emergency_gap != null && latest.emergency_gap > 0
            ? `（距 ${targetMonths} 个月保守目标缺口 ¥${Number(latest.emergency_gap).toLocaleString()}）`
            : ''}
        </p>
      )}
    </Card>
  )
}
