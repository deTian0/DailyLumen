import { useMemo, useState } from 'react'
import { api } from '../lib/api'
import { useAsync } from '../lib/useAsync'
import { Card, ErrorBox, Loading, Stat } from '../components/Common'
import { EChart } from '../components/EChart'
import { buildChartOption } from '../lib/chartOption'
import { useTheme } from '../lib/ThemeContext'

const CHARTS = [
  { id: 'trends', label: '四维趋势' },
  { id: 'body', label: '体征' },
  { id: 'training', label: '训练' },
  { id: 'nutrition', label: '营养' },
]
const DIM_NAME = {
  health_score: '健康',
  work_score: '工作',
  learn_score: '学习',
  life_score: '生活',
  system_score: '系统',
}

const RANGES = [
  { id: 0, label: '全部' },
  { id: 7, label: '近 7 天' },
  { id: 30, label: '近 30 天' },
  { id: 90, label: '近 90 天' },
]

function sliceChartData(raw, days) {
  if (!raw || !days || !Array.isArray(raw.dates) || raw.dates.length <= days) return raw
  const start = raw.dates.length - days
  const next = { ...raw, dates: raw.dates.slice(start) }
  if (Array.isArray(raw.series)) {
    next.series = raw.series.map((s) => (
      Array.isArray(s.values) ? { ...s, values: s.values.slice(start) } : s
    ))
  }
  return next
}

// W16：前端自绘图（ECharts 吃 /api/charts/{kind}.json，与 SVG 同源）
function ChartView({ kind, label, rangeDays }) {
  const { theme } = useTheme()
  const data = useAsync((signal) => api.chartJson(kind, { signal }), [kind])
  const option = useMemo(() => {
    if (!data.data) return null
    const sliced = sliceChartData(data.data, rangeDays)
    const opt = buildChartOption(sliced, theme)
    if (!opt) return null
    const unitMap = { body: 'kg', nutrition: 'kcal', training: 'min' }
    const u = unitMap[kind]
    return {
      ...opt,
      tooltip: {
        ...opt.tooltip,
        valueFormatter: u ? (v) => (v == null ? '—' : `${v} ${u}`) : opt.tooltip?.valueFormatter,
      },
    }
  }, [data.data, theme, rangeDays, kind])
  return (
    <div className="chart-well" aria-busy={data.loading}>
      {data.error ? (
        <div className="state state-error" role="alert">
          <div>{label}图生成失败（可能该类数据为空或库未就绪）</div>
          <button type="button" className="btn-ghost" onClick={data.reload}>重试</button>
        </div>
      ) : !option ? (
        <Loading label={`正在生成${label}图…`} />
      ) : (
        <EChart option={option} kind={kind} ariaLabel={`${label}图表`} />
      )}
    </div>
  )
}

function PhoneStructureView({ days }) {
  const { theme } = useTheme()
  const data = useAsync(
    (signal) => api.phoneStructure({ days }, { signal }),
    [days],
  )
  const option = useMemo(() => {
    const cats = data.data?.categories || []
    if (!cats.length) return null
    const isDark = theme === 'dark'
    return {
      backgroundColor: 'transparent',
      tooltip: { trigger: 'item', formatter: '{b}: {c} 分钟 ({d}%)' },
      legend: {
        orient: 'vertical',
        left: 'left',
        textStyle: { color: isDark ? '#ddd' : '#333' },
      },
      series: [{
        type: 'pie',
        radius: ['35%', '65%'],
        data: cats.map((c) => ({ name: c.category, value: c.minutes })),
        label: { color: isDark ? '#ddd' : '#333' },
      }],
    }
  }, [data.data, theme])

  if (data.error) {
    return <ErrorBox error={data.error} onRetry={data.reload} />
  }
  if (!data.data) return <Loading label="加载手机使用结构…" />
  if (!(data.data.categories || []).length) {
    return <p className="muted">近 {days} 天尚无 app_usage 明细（可用 screen-apps 导入）。</p>
  }
  const tops = data.data.top_apps || []
  const corr = data.data.correlate_sleep || {}
  const reading = data.data.reading_vs_learn || {}
  return (
    <>
      <div className="chart-well" style={{ minHeight: 260 }}>
        {option && (
          <EChart option={option} kind="phone-structure" ariaLabel="手机使用类别占比" />
        )}
      </div>
      <ul className="task-list" aria-label="Top 应用">
        {tops.map((a) => (
          <li key={a.app_name} className="task">
            <div className="task-body">
              <div className="title">{a.app_name}</div>
              <div className="sub">{a.minutes} 分钟</div>
            </div>
          </li>
        ))}
      </ul>
      <p className="hint">
        {corr.sufficient
          ? `${corr.label}: n=${corr.n} · r=${corr.r}（${corr.strength}）· 相关≠因果`
          : `${corr.label || '应用合计 ↔ 睡眠'}: n=${corr.n ?? 0} 样本不足，仅作观察`}
      </p>
      {reading.note && (
        <p className="hint" data-testid="reading-vs-learn">
          阅读类 {reading.reading_category_minutes ?? 0} 分钟
          {' · '}
          learn_h 合计 {reading.learn_h_sum ?? 0} h
          {' · '}
          {reading.note}
        </p>
      )}
    </>
  )
}

export default function Analytics({ toast }) {
  const [kind, setKind] = useState('trends')
  const [rangeDays, setRangeDays] = useState(30)
  const stats = useAsync((signal) => api.stats({ signal }), [])
  const corr = useAsync((signal) => api.life('correlate', { max_lag: 3 }, { signal }), [])
  const s = stats.data

  async function downloadSvg() {
    try {
      const url = await api.blobUrl(api.chartPath(kind))
      const a = document.createElement('a')
      a.href = url
      a.download = `dailylumen-${kind}.svg`
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch {
      toast?.('导出 SVG 失败')
    }
  }

  return (
    <>
      <header className="topbar">
        <div>
          <h1>分析</h1>
          <p className="subtitle">数据概览与图表（与 CLI `stats` / `chart` 同源）</p>
        </div>
      </header>
      {stats.error ? (
        <ErrorBox error={stats.error} onRetry={stats.reload} />
      ) : !s ? (
        <Loading />
      ) : (
        <>
          <section className="stats" aria-label="数据概览">
            <Stat label="入库天数" value={s.days} sub={`最新 ${s.latest_date}`} />
            <Stat label="打卡记录" value={s.tracks} sub={`习惯日志 ${s.habit_logs}`} />
            <Stat label="历史缺口" value={`${s.history_gap_days} 天`} sub={`${s.history_gaps.length} 段`}
              tone={s.history_gap_days ? 'amber' : 'green'} />
            <Stat label="库" value={`${s.db_size_kb} KB`} sub={`schema v${s.schema_version}`} />
          </section>
          {s.history_gaps?.length > 0 && (
            <details style={{ marginBottom: 14 }}>
              <summary className="muted" style={{ cursor: 'pointer', fontSize: 13 }}>
                查看 {s.history_gaps.length} 段历史缺口明细
              </summary>
              <ul className="task-list" style={{ marginTop: 6 }}>
                {s.history_gaps.map((g, i) => (
                  <li key={i} className="task">
                    <span className="dot" aria-hidden="true" />
                    <div className="task-body">
                      <div className="title">{g.start || g[0]} ~ {g.end || g[1]}</div>
                    </div>
                    <span className="pill">{g.days ?? g[2] ?? ''} 天</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
          <Card title="四维分布" meta="全量历史">
            <div className="md-table" tabIndex={0} role="region" aria-label="四维分布表">
              <table>
                <thead>
                  <tr>
                    <th scope="col">维度</th><th scope="col">天数</th><th scope="col">均值</th>
                    <th scope="col">中位</th><th scope="col">最低</th><th scope="col">最高</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(s.scores?.dims || {}).map(([k, d]) => (
                    <tr key={k}>
                      <th scope="row">{DIM_NAME[k] || k}</th>
                      <td>{d.n}</td><td>{d.avg}</td><td>{d.median}</td><td>{d.min}</td><td>{d.max}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      <Card title="图表" className="chart-card"
        actions={
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
            <div className="seg" role="group" aria-label="时间范围">
              {RANGES.map((r) => (
                <button key={r.id} type="button" className={`seg-btn ${rangeDays === r.id ? 'active' : ''}`}
                  aria-pressed={rangeDays === r.id} onClick={() => setRangeDays(r.id)}>
                  {r.label}
                </button>
              ))}
            </div>
            <div className="seg" role="group" aria-label="图表类型">
              {CHARTS.map((c) => (
                <button key={c.id} type="button" className={`seg-btn ${kind === c.id ? 'active' : ''}`}
                  aria-pressed={kind === c.id} onClick={() => setKind(c.id)}>
                  {c.label}
                </button>
              ))}
            </div>
            <button type="button" className="btn-ghost btn-sm" onClick={downloadSvg}>导出 SVG</button>
          </div>
        }>
        {kind === 'trends' && (
          <p className="chart-hint">默认只显示前两条主系列；点图例可开关其余维度。</p>
        )}
        <ChartView kind={kind} label={CHARTS.find((c) => c.id === kind).label} rangeDays={rangeDays} />
      </Card>

      <Card
        title="手机使用结构"
        meta={`近 ${rangeDays || 30} 天 · app_usage`}
      >
        <PhoneStructureView days={rangeDays || 30} />
      </Card>

      <Card title="跨维滞后相关（lag 0–3 天）" meta={corr.data?.data?.disclaimer || '相关≠因果'}>
        {corr.error ? (
          <ErrorBox error={corr.error} onRetry={corr.reload} />
        ) : !corr.data ? (
          <Loading label="正在计算滞后相关…" />
        ) : (
          <div className="md-table" tabIndex={0} role="region" aria-label="滞后相关表">
            <table>
              <thead>
                <tr>
                  <th scope="col">指标对</th>
                  <th scope="col">lag 0d</th>
                  <th scope="col">lag +1d</th>
                  <th scope="col">lag +2d</th>
                  <th scope="col">lag +3d</th>
                </tr>
              </thead>
              <tbody>
                {(corr.data.data?.pairs || []).map((p) => (
                  <tr key={`${p.left}-${p.right}`}>
                    <th scope="row">{p.label}</th>
                    {(p.lags || []).map((lg) => (
                      <td key={lg.lag}>
                        {!lg.sufficient
                          ? `数据不足 (n=${lg.n})`
                          : lg.r === null
                            ? `— (n=${lg.n})`
                            : `${lg.r >= 0 ? '+' : ''}${lg.r.toFixed(3)} (n=${lg.n}, ${lg.confidence})`}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  )
}
