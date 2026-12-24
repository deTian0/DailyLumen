import { useMemo } from 'react'
import { Card, Empty, Stat } from '../Common.jsx'
import { EChart } from '../EChart.jsx'
import { useTheme } from '../../lib/ThemeContext.jsx'

const fmtCny = (v) => (v == null ? '—' : `¥${Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`)

export default function FinanceOverview({ summary, cross, trend = [], onSelectMonth }) {
  const { theme } = useTheme()
  const isDark = theme === 'dark'

  const trendOption = useMemo(() => {
    const items = trend || []
    const textColor = isDark ? '#cbd5e1' : '#334155'
    const gridColor = isDark ? 'rgba(148,163,184,0.18)' : 'rgba(15,23,42,0.08)'
    return {
      tooltip: { trigger: 'axis' },
      legend: { data: ['总收入', '总支出', '储蓄率'], textStyle: { color: textColor } },
      grid: { left: 56, right: 48, top: 36, bottom: 28 },
      xAxis: {
        type: 'category',
        data: items.map((d) => d.month),
        axisLabel: { color: textColor },
      },
      yAxis: [
        {
          type: 'value',
          axisLabel: { color: textColor, formatter: (v) => `¥${v}` },
          splitLine: { lineStyle: { color: gridColor } },
        },
        {
          type: 'value',
          axisLabel: { color: textColor, formatter: (v) => `${v}%` },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: '总收入',
          type: 'bar',
          data: items.map((d) => d.income),
          itemStyle: { color: isDark ? '#4ade80' : '#15803d', borderRadius: [3, 3, 0, 0] },
        },
        {
          name: '总支出',
          type: 'bar',
          data: items.map((d) => d.expense),
          itemStyle: { color: isDark ? '#fb923c' : '#c2410c', borderRadius: [3, 3, 0, 0] },
        },
        {
          name: '储蓄率',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: items.map((d) => d.saving_rate),
          itemStyle: { color: isDark ? '#60a5fa' : '#1d4ed8' },
          lineStyle: { width: 2 },
        },
      ],
    }
  }, [trend, isDark])

  const catOption = useMemo(() => {
    const items = (summary?.by_cat1 || []).slice(0, 10).reverse()
    const textColor = isDark ? '#cbd5e1' : '#334155'
    const gridColor = isDark ? 'rgba(148,163,184,0.18)' : 'rgba(15,23,42,0.08)'
    return {
      tooltip: { trigger: 'axis' },
      grid: { left: 84, right: 24, top: 16, bottom: 24 },
      xAxis: {
        type: 'value',
        axisLabel: { color: textColor },
        splitLine: { lineStyle: { color: gridColor } },
      },
      yAxis: {
        type: 'category',
        data: items.map((d) => d.cat1),
        axisLabel: { color: textColor },
      },
      series: [
        {
          name: '支出',
          type: 'bar',
          data: items.map((d) => d.amount),
          itemStyle: { color: isDark ? '#60a5fa' : '#1d4ed8', borderRadius: [0, 3, 3, 0] },
        },
      ],
    }
  }, [summary, isDark])

  if (!summary) return <Empty>该月暂无财务流水数据。</Empty>

  const nw = summary.net_worth
  const mom = summary.mom_diff || {}
  const incSub = mom.income_diff != null ? `较上月 ${mom.income_diff >= 0 ? '+' : ''}${fmtCny(mom.income_diff)}` : '无上月数据'
  const expSub = summary.total_budget != null
    ? `预算已用 ${summary.budget_total_used_pct}%`
    : (mom.expense_diff != null ? `较上月 ${mom.expense_diff >= 0 ? '+' : ''}${fmtCny(mom.expense_diff)}` : '含退款负向冲抵')
  const srText = summary.saving_rate != null ? `${summary.saving_rate.toFixed(1)}%` : '—'
  const natureEntries = Object.entries(summary.by_nature || {})
  const natureColors = { 刚性: '#1d4ed8', 自我投资: '#15803d', 弹性: '#c2410c' }

  return (
    <div style={{ display: 'grid', gap: 'var(--sp-4, 16px)' }}>
      <div className="stats-row" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 12 }}>
        <Stat label="总收入" value={fmtCny(summary.income_total)} sub={incSub} tone="ok" />
        <Stat label="总支出" value={fmtCny(summary.expense_total)} sub={expSub} tone={summary.budget_total_used_pct > 100 ? 'crit' : undefined} />
        <Stat label="净结余 / 储蓄率" value={fmtCny(summary.net_saving)} sub={`储蓄率 ${srText}`} tone={summary.net_saving >= 0 ? 'ok' : 'warn'} />
        <Stat
          label="净资产 / 应急金"
          value={nw ? fmtCny(nw.net_worth) : '未录入快照'}
          sub={nw ? `应急金覆盖 ${nw.emergency_months != null ? `${nw.emergency_months} 个月` : '—'}` : '前往「净资产与预算」录入'}
        />
        <Stat
          label="日均餐饮 / 高频小额"
          value={fmtCny(summary.daily_food_avg)}
          sub={`<¥20 共 ${summary.small_freq_count} 笔 / ${fmtCny(summary.small_freq_total)}`}
        />
        <Stat
          label="记账完整度 / 信用占比"
          value={`${summary.completeness_pct}%`}
          sub={`${summary.active_days}/${summary.days_in_month} 天 · 信用 ${summary.credit_ratio?.amount_pct ?? 0}%`}
        />
      </div>

      {summary.drift_alerts?.length > 0 && (
        <div className="banner banner-warn" role="status">
          <strong>类别漂移预警：</strong>
          {summary.drift_alerts.map((a) => (
            <span key={a.cat1} style={{ marginRight: 12 }}>
              {a.cat1} {fmtCny(a.amount)}（{a.ratio}× 近6月中位数 {fmtCny(a.median_6m)}）
            </span>
          ))}
        </div>
      )}

      {trend.length > 0 && (
        <Card
          title="近 12 月收支与储蓄率趋势"
          meta="点击月份可快速切换"
          actions={onSelectMonth && (
            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
              {trend.slice(-4).map((t) => (
                <button
                  key={t.month}
                  type="button"
                  className={t.month === summary.month ? 'btn-primary' : 'btn-ghost'}
                  onClick={() => onSelectMonth(t.month)}
                  style={{ fontSize: 12, padding: '2px 8px' }}
                >
                  {t.month}
                </button>
              ))}
            </div>
          )}
        >
          <EChart option={trendOption} style={{ width: '100%', height: 280 }} ariaLabel="近12月收支与储蓄率趋势图" />
        </Card>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 16 }}>
        <Card title="一级分类支出分布">
          <EChart option={catOption} style={{ width: '100%', height: 280 }} ariaLabel="一级分类支出分布图" />
        </Card>

        <Card title="支出性质与预算进度">
          <div style={{ display: 'flex', height: 14, borderRadius: 7, overflow: 'hidden', marginBottom: 10, background: 'var(--bg-muted, rgba(148,163,184,0.2))' }}>
            {natureEntries.map(([name, info]) => (
              <div
                key={name}
                title={`${name}: ${fmtCny(info.amount)} (${info.pct}%)`}
                style={{ width: `${Math.max(0, info.pct)}%`, background: natureColors[name] || '#64748b' }}
              />
            ))}
          </div>
          <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', fontSize: 13, marginBottom: 14 }}>
            {natureEntries.map(([name, info]) => (
              <span key={name}>
                <span style={{ display: 'inline-block', width: 9, height: 9, borderRadius: 2, background: natureColors[name] || '#64748b', marginRight: 5 }} />
                {name} {fmtCny(info.amount)}（{info.pct}%）
              </span>
            ))}
          </div>

          <div style={{ display: 'grid', gap: 8 }}>
            {(summary.by_cat1 || []).slice(0, 8).map((c) => {
              const pct = c.budget_used_pct
              const barColor = pct == null ? '#64748b' : pct > 100 ? '#dc2626' : pct > 80 ? '#d97706' : '#15803d'
              return (
                <div key={c.cat1} style={{ fontSize: 13 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 2 }}>
                    <span>{c.cat1}</span>
                    <span>
                      {fmtCny(c.amount)}
                      {c.budget != null ? ` / ${fmtCny(c.budget)} (${pct}%)` : `（${c.pct}%）`}
                    </span>
                  </div>
                  <div style={{ height: 6, borderRadius: 3, background: 'var(--bg-muted, rgba(148,163,184,0.2))', overflow: 'hidden' }}>
                    <div style={{ height: '100%', width: `${Math.min(100, pct != null ? pct : c.pct)}%`, background: barColor }} />
                  </div>
                </div>
              )
            })}
          </div>
        </Card>
      </div>

      <Card title="与每日复盘交叉洞察">
        {!cross || (!cross.available && !cross.late_night?.count) ? (
          <Empty>当月暂无足够的每日复盘/学习/训练记录可联动。</Empty>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12, fontSize: 13 }}>
            <div>
              <strong>深夜消费（23:00–05:00）</strong>
              <p style={{ margin: '4px 0 0' }}>
                {cross.late_night?.count ?? 0} 笔 / {fmtCny(cross.late_night?.total ?? 0)}
                {cross.late_night?.avg_sleep_h != null ? `，相关日均睡眠 ${cross.late_night.avg_sleep_h}h` : ''}
              </p>
            </div>
            <div>
              <strong>情绪/状态 vs 弹性消费</strong>
              <p style={{ margin: '4px 0 0' }}>
                {cross.mood_spend?.available
                  ? `低分日日均 ${fmtCny(cross.mood_spend.low_day_flex_avg)} vs 高分日日均 ${fmtCny(cross.mood_spend.high_day_flex_avg)}（中位分 ${cross.mood_spend.median_score}）`
                  : '当月复盘评分样本不足'}
              </p>
            </div>
            <div>
              <strong>自我投资转化</strong>
              <p style={{ margin: '4px 0 0' }}>
                学习：{fmtCny(cross.roi?.learn_spend ?? 0)}
                {cross.roi?.learn_minutes != null ? ` / ${cross.roi.learn_minutes}min（${fmtCny(cross.roi.learn_cost_per_hour)}/h）` : ''}
                <br />
                健身：{fmtCny(cross.roi?.fitness_spend ?? 0)}
                {cross.roi?.training_count != null ? ` / ${cross.roi.training_count}次（${fmtCny(cross.roi.cost_per_session)}/次）` : ''}
              </p>
            </div>
          </div>
        )}
      </Card>

      <Card title="单笔支出 Top 10">
        {!summary.top_expenses?.length ? (
          <Empty>当月无支出明细。</Empty>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
              <thead>
                <tr>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>日期</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>分类</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>账户</th>
                  <th style={{ textAlign: 'right', padding: '6px 8px' }}>金额</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>备注</th>
                </tr>
              </thead>
              <tbody>
                {summary.top_expenses.map((x, idx) => (
                  <tr key={`${x.date}-${idx}`} style={{ borderTop: '1px solid var(--border, rgba(148,163,184,0.2))' }}>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>{x.date}</td>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>{x.cat2 ? `${x.cat1}>${x.cat2}` : x.cat1}</td>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>{x.account}</td>
                    <td style={{ padding: '6px 8px', textAlign: 'right', whiteSpace: 'nowrap' }}>{fmtCny(x.amount)}</td>
                    <td style={{ padding: '6px 8px' }}>{x.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  )
}
