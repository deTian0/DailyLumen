import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { hashQuery } from '../lib/route'
import { useAsync } from '../lib/useAsync'
import { Card, ErrorBox, Loading, Prose, Stat, StatusMark } from '../components/Common'
import { ClickupHabitWrite } from '../components/ClickupHabitWrite'
import { DailyPullWrite } from '../components/DailyPullWrite'
import { DraftWrite } from '../components/DraftsWrite'
import { KeepStrongWrite } from '../components/KeepStrongWrite'
import { KeepstrongSyncWrite } from '../components/KeepstrongSyncWrite'
import { PromiseDetailList } from '../components/life/PromiseDetailList'
import { PathCard } from '../components/PathCard'
import { WriteFlow } from '../components/WriteFlow'

// habits sync 预览：只列将写入 habit_logs 的行；personal_tracks 明示不动（R3 分区）
function HabitsPreview(p) {
  return (
    <>
      <p className="muted">
        {p.date} · 拉取 {p.fetched} 条 → 写入 <code>{p.target_table}</code>（{p.rows.length} 行）；
        不动 <code>{(p.untouched || []).join(', ')}</code>（补剂 / 护肤勾选另算）。
      </p>
      <ul className="task-list" aria-label="将写入的习惯">
        {p.rows.map((r) => (
          <li key={r.habit_key} className={`task ${r.done ? 'task-done' : 'task-open'}`}>
            <span className="dot" aria-hidden="true" />
            <div className="task-body"><div className="title">{r.item}</div><div className="sub">{r.habit_key}</div></div>
            <StatusMark tone={r.done ? 'ok' : 'muted'} label={r.done ? '完成' : '未完成'} />
          </li>
        ))}
      </ul>
    </>
  )
}
const TABS = [
  { id: 'morning', group: '每日指引', label: '晨间简报', supportsDate: true, load: (s, d) => api.steward('morning', d ? { date: d } : {}, { signal: s }) },
  { id: 'evening', group: '每日指引', label: '夜间复盘指引', supportsDate: true, load: (s, d) => api.steward('evening', d ? { date: d } : {}, { signal: s }) },
  { id: 'day-help', group: '每日指引', label: '一日三步', cli: 'day-help', supportsDate: true, load: (s, d) => api.life('day-help', d ? { date: d } : {}, { signal: s }) },
  { id: 'body', group: '身体与训练', label: '体征', load: (s) => api.life('body', {}, { signal: s }) },
  { id: 'coach', group: '身体与训练', label: '训练', supportsDate: true, load: (s, d) => api.life('coach', d ? { date: d } : {}, { signal: s }) },
  { id: 'nutrition', group: '身体与训练', label: '营养', supportsDate: true, load: (s, d) => api.life('nutrition', d ? { date: d } : {}, { signal: s }) },
  { id: 'habits', group: '身体与训练', label: '习惯', supportsDate: true, load: (s, d) => api.life('habits', d ? { date: d } : {}, { signal: s }) },
  { id: 'week-done', group: '复盘督导', label: '本周做成', cli: 'week-done', load: (s) => api.life('week-done', {}, { signal: s }) },
  { id: 'streaks', group: '复盘督导', label: '连续天数', cli: 'week（streak 段）', load: (s) => api.life('streaks', {}, { signal: s }) },
  { id: 'steward-week', group: '复盘督导', label: '周管家', cli: 'steward --slot week', load: (s) => api.steward('week', {}, { signal: s }) },
  { id: 'tutor', group: '复盘督导', label: '学习', supportsDate: true, load: (s, d) => api.life('tutor', d ? { date: d } : {}, { signal: s }) },
  { id: 'promises', group: '复盘督导', label: '承诺兑现', load: (s) => api.life('promises', {}, { signal: s }) },
  { id: 'correlate', group: '草稿与关联', label: '跨维关联', load: (s) => api.life('correlate', {}, { signal: s }) },
  { id: 'drafts', group: '草稿与关联', label: '候选草稿', cli: 'promise-draft / three-things-draft / improve-draft', load: () => Promise.resolve({ data: null, text: '' }) },
]
const PRIMARY_TAB_IDS = new Set(['morning', 'evening', 'coach', 'habits', 'promises'])
const TAB_GROUPS = ['每日指引', '身体与训练', '复盘督导', '草稿与关联']

const n = (v, unit = '') => (v === null || v === undefined ? '—' : `${v}${unit}`)
const pct = (r) => (r === null || r === undefined ? '—' : `${Math.round(r * 100)}%`)

function Highlights({ id, d }) {
  if (!d) return null
  if (id === 'morning') {
    const s = d.scores
    return (
      <section className="stats" aria-label="晨间摘要">
        <Stat label={`昨日系统分${s ? ` · ${s.date.slice(5)}` : ''}`} value={n(s?.system_score)}
          sub={s ? `健康 ${n(s.health_score)} · 工作 ${n(s.work_score)} · 学习 ${n(s.learn_score)} · 生活 ${n(s.life_score)}` : '昨日未入库'} />
        <Stat label="绝对熔断" value={d.fuse?.absolute_count ?? '—'}
          tone={d.fuse?.absolute_count ? 'red' : 'green'}
          sub={d.fuse?.absolute_count ? d.fuse.absolute.map((f) => f.label).join('、') : '无'} />
        <Stat label="今日宏量目标" value={`${n(d.diet_targets?.protein_g, 'g')}`}
          sub={`蛋白 · 碳水 ${n(d.diet_targets?.carbs_g, 'g')} · 脂肪 ${n(d.diet_targets?.fat_g, 'g')}`} />
        <Stat label="训练" value={d.training?.plan_name || '未判断'} sub={d.training?.hint || d.training?.weekday_cn} />
      </section>
    )
  }
  if (id === 'evening') {
    return (
      <Card title={`今晚复盘 ${d.as_of}`} meta={d.day_in_db ? '当日已入库' : '当日尚未入库'}>
        <ol className="steps">
          {(d.steps || []).map((st) => (
            <li key={st.id}>
              <div className="title">{st.title}</div>
              {st.cmd && <code>{st.cmd}</code>}
              {st.note && <div className="sub">{st.note}</div>}
            </li>
          ))}
        </ol>
      </Card>
    )
  }
  if (id === 'body') {
    return (
      <section className="stats" aria-label="体征摘要">
        <Stat label={`最新体重${d.latest ? ` · ${d.latest.date.slice(5)}` : ''}`} value={n(d.latest?.weight_kg, ' kg')}
          sub={`7 日均 ${n(d.ma7, ' kg')}`} />
        <Stat label="BMI" value={n(d.bmi)} sub={d.bmi_band} tone={d.bmi_band === '正常' ? 'green' : 'amber'} />
        <Stat label="目标区间" value={d.targets ? `${d.targets.weight_kg_low}–${d.targets.weight_kg_high}` : '—'}
          sub={d.distance_to_target != null ? `距目标 ${d.distance_to_target} kg` : undefined} />
        <Stat label="周变化" value={n(d.weekly_delta, ' kg')} sub={`共 ${d.count} 条记录`} />
      </section>
    )
  }
  if (id === 'nutrition') {
    const below = d.day_gap?.below || []
    return (
      <section className="stats" aria-label="营养摘要">
        <Stat label={`当日热量 · ${d.as_of?.slice(5)}`} value={n(d.day_gap?.diet_kcal, ' kcal')}
          sub={`近 ${d.recent_days} 日均 ${n(d.window_avg?.diet_kcal, ' kcal')}`} />
        <Stat label="当日缺口" value={below.length ? below.map((b) => b.label).join('、') : '无'}
          tone={below.length ? 'amber' : 'green'}
          sub={below.map((b) => `${b.label} ${b.actual}/${b.target}g`).join(' · ') || '宏量达标'} />
        <Stat label="建议补充" value={d.suggestions?.[0] ? d.suggestions[0].name : '—'}
          sub={d.suggestions?.[0] ? `${d.suggestions[0].amount}${d.suggestions[0].unit} · 补${d.suggestions[0].for_label}` : undefined} />
        <Stat label="极低热量连续" value={`${d.extreme?.streak ?? 0} 天`} tone={d.extreme?.triggered ? 'red' : undefined}
          sub={`阈值 ${d.extreme?.threshold} kcal × ${d.extreme?.need_days} 天`} />
      </section>
    )
  }
  if (id === 'coach') {
    const c = d.completion || {}
    return (
      <section className="stats" aria-label="训练摘要">
        <Stat label="本窗口完成" value={`${n(c.completed)}${c.planned ? `/${c.planned}` : ''}`} sub={`完成率 ${pct(c.ratio)}`} />
        <Stat label="训练次数" value={d.sessions_in_window ?? '—'} sub={`动作 ${d.items_in_window ?? '—'} 条`} />
        <Stat label="建议" value={(d.suggestions || []).length} sub="条（详见下方全文）" />
      </section>
    )
  }
  if (id === 'tutor') {
    return (
      <section className="stats" aria-label="学习摘要">
        <Stat label="今日待复习" value={(d.due_today || []).length} />
        <Stat label="逾期复习" value={(d.overdue || []).length} tone={(d.overdue || []).length ? 'red' : 'green'} />
        <Stat label="队列总量" value={d.queue_total ?? '—'} sub="以最近一次 CLI tutor 重建为准" />
        <Stat label="学习路径" value={(d.paths || []).length} sub="进度只读展示，不催不告警" />
      </section>
    )
  }
  if (id === 'promises') {
    const c = d.counts || {}
    return (
      <section className="stats" aria-label="承诺摘要">
        <Stat label="兑现率" value={pct(d.rate)} tone={d.rate >= 0.6 ? 'green' : 'amber'} />
        <Stat label="已兑现" value={n(c.fulfilled)} tone="green" />
        <Stat label="未兑现" value={n(c.missed)} tone={c.missed ? 'red' : undefined} />
        <Stat label="无法判定" value={n(c.unmapped)} sub={`无数据 ${n(c.no_data)}`} />
      </section>
    )
  }
  if (id === 'week-done') {
    return (
      <section className="stats" aria-label="本周做成摘要">
        <Stat label="ClickUp 完成" value={n(d.clickup_total)} sub={`${d.start} ~ ${d.end}`}
          tone={d.clickup_total ? 'green' : undefined} />
        <Stat label="复盘三件事" value={n(d.three_total)} sub={`${(d.three_things || []).length} 天有记录`} />
      </section>
    )
  }
  if (id === 'streaks') {
    return (
      <section className="stats" aria-label="连续天数摘要">
        <Stat label="复盘入库" value={n(d.review?.current, ' 天')} sub={d.review?.as_of ? `截至 ${d.review.as_of}` : undefined} tone="green" />
        <Stat label="训练达标" value={n(d.training?.current, ' 个训练日')} />
      </section>
    )
  }
  return null
}

export default function Life({ toast, health }) {
  const initialTab = () => {
    const q = hashQuery('tab')
    return TABS.some((t) => t.id === q) ? q : 'morning'
  }
  const [tab, setTab] = useState(initialTab)
  const [pickedDate, setPickedDate] = useState('')
  const cur = TABS.find((t) => t.id === tab) || TABS[0]
  const res = useAsync((signal) => cur.load(signal, cur.supportsDate ? pickedDate : ''), [tab, pickedDate])
  const patterns = useAsync(
    (signal) => (tab === 'promises' ? api.themePatterns({ days: 90 }, { signal }) : Promise.resolve(null)),
    [tab],
  )
  useEffect(() => {
    const onHash = () => {
      const q = hashQuery('tab')
      if (TABS.some((t) => t.id === q)) setTab(q)
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  useEffect(() => {
    // D2/D3 CTA：#/life?tab=coach|habits&focus=keepstrong-sync|clickup-habit|habits-sync
    const focus = hashQuery('focus')
    if (!focus) return
    const okCoach = tab === 'coach' && (focus === 'keepstrong-sync' || focus === 'clickup-habit')
    const okHabits = tab === 'habits' && focus === 'habits-sync'
    if (!okCoach && !okHabits) return
    const t = window.setTimeout(() => {
      document.getElementById(focus)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 80)
    return () => window.clearTimeout(t)
  }, [tab, res.data])
  return (
    <>
      <header className="topbar">
        <div>
          <h1>生活管家</h1>
          <p className="subtitle">健康 / 训练 / 营养 / 习惯 / 学习 / 承诺（与 CLI 同名命令同源；{health?.readonly === false ? '写已开启：习惯可预览后同步' : '只读'}；不计入四维评分）</p>
        </div>
      </header>
      <div
        className="tabs"
        role="tablist"
        aria-label="管家领域"
        onKeyDown={(e) => {
          const i = TABS.findIndex((t) => t.id === tab)
          let next = -1
          if (e.key === 'ArrowRight') next = (i + 1) % TABS.length
          else if (e.key === 'ArrowLeft') next = (i - 1 + TABS.length) % TABS.length
          else if (e.key === 'Home') next = 0
          else if (e.key === 'End') next = TABS.length - 1
          if (next >= 0) {
            e.preventDefault()
            const id = TABS[next].id
            setTab(id)
            window.history.replaceState(null, '', `#/life?tab=${id}`)
            document.getElementById(`ltab-${id}`)?.focus()
          }
        }}
      >
        {TABS.filter((t) => PRIMARY_TAB_IDS.has(t.id) || t.id === tab).map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`ltab-${t.id}`}
            tabIndex={tab === t.id ? 0 : -1}
            aria-selected={tab === t.id}
            aria-controls="lpanel"
            className={`tab ${tab === t.id ? 'active' : ''}`}
            onClick={() => {
              setTab(t.id)
              window.history.replaceState(null, '', `#/life?tab=${t.id}`)
            }}
          >
            {t.label}
          </button>
        ))}
        <select
          aria-label="更多生活管家视图"
          value={PRIMARY_TAB_IDS.has(tab) ? '' : tab}
          onChange={(e) => {
            const id = e.target.value
            if (!id) return
            setTab(id)
            window.history.replaceState(null, '', `#/life?tab=${id}`)
          }}
          style={{
            fontSize: 13,
            padding: '6px 10px',
            borderRadius: 999,
            border: '1px solid var(--border)',
            background: 'var(--surface)',
            color: 'var(--text)',
            cursor: 'pointer',
          }}
        >
          <option value="">更多视图 ▾</option>
          {TAB_GROUPS.map((gName) => {
            const opts = TABS.filter((t) => t.group === gName && !PRIMARY_TAB_IDS.has(t.id))
            if (!opts.length) return null
            return (
              <optgroup key={gName} label={gName}>
                {opts.map((t) => (
                  <option key={t.id} value={t.id}>{t.label}</option>
                ))}
              </optgroup>
            )
          })}
        </select>
      </div>
      {cur.supportsDate && (
        <div className="picker" style={{ marginBottom: 12 }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
            查看日期
            <input
              type="date"
              value={pickedDate || (/^\d{4}-\d{2}-\d{2}$/.test(res.data?.data?.as_of || '') ? res.data.data.as_of : '')}
              onChange={(e) => setPickedDate(e.target.value)}
              aria-label="选择管家查看日期"
            />
          </label>
          {pickedDate && (
            <button type="button" className="btn-ghost btn-sm" onClick={() => setPickedDate('')}>
              回到默认日
            </button>
          )}
        </div>
      )}
      <div role="tabpanel" id="lpanel" aria-labelledby={`ltab-${tab}`} aria-busy={res.loading}>
        {res.error ? <ErrorBox error={res.error} onRetry={res.reload} />
          : !res.data || res.loading ? <Loading />
          : (
            <>
              {tab === 'tutor' && res.data.queue_rebuilt === false && (
                <div className="banner" role="note">
                  看板不重建复习队列；如需刷新队列请在命令行执行 <code>python -m review_tool tutor</code>。
                </div>
              )}
              {tab === 'tutor' && res.data.data && (
                <PathCard
                  paths={res.data.data.paths || []}
                  date={pickedDate || res.data.data.as_of}
                  health={health}
                />
              )}
              {res.data.data && <Highlights id={tab} d={res.data.data} />}
              {tab === 'habits' && (
                <>
                  <ClickupHabitWrite health={health} toast={toast} />
                  <div id="habits-sync">
                    <Card title="同步 ClickUp 习惯" meta="写 habit_logs · 与 personal_tracks 分区">
                      <WriteFlow action="habits-sync" params={{}} health={health} toast={toast}
                        title="今日习惯同步" desc="从 ClickUp「习惯与打卡」拉今日完成态，预览后确认写入（写前自动备份库）。代勾练练健身请用上方卡（只写 ClickUp）。"
                        renderPreview={HabitsPreview} confirmLabel="确认同步" onDone={res.reload} />
                    </Card>
                  </div>
                </>
              )}
              {tab === 'coach' && (
                <>
                  <div id="keepstrong-sync">
                    <KeepstrongSyncWrite health={health} toast={toast} onSynced={res.reload} />
                  </div>
                  <KeepStrongWrite health={health} toast={toast} />
                  <div id="clickup-habit">
                    <ClickupHabitWrite health={health} toast={toast} />
                  </div>
                </>
              )}
              {tab === 'evening' && (
                <div id="daily-pull">
                  <DailyPullWrite health={health} toast={toast} onPulled={res.reload} />
                </div>
              )}
              {tab === 'drafts' && (
                <>
                  <DraftWrite kind="promise-draft" health={health} toast={toast}
                    title="明日 Top 3 候选" date=""
                    desc="从 ClickUp 到期未完成 / 逾期 / 进行中取候选（机器只搬运）；确认后落收件箱 md，勾 ≤3 条回填「四、明日 Top 3」。" />
                  <DraftWrite kind="three-things-draft" health={health} toast={toast}
                    title="今日三件事候选" date=""
                    desc="从 ClickUp 当日已完成取候选（有产出优先）；确认后落收件箱 md，勾 ≤3 条回填「二、今日三件事」。" />
                  <DraftWrite kind="improve-draft" health={health} toast={toast}
                    title="改进点取数骨架" date=""
                    desc="ai-context 同源取近 7 日数字落骨架；排序查书仍须走 life-decision-guide 会话，勾 1 条回填「三、一个改进点」。" />
                </>
              )}
              {tab === 'promises' && patterns.data?.summary_line && (
                <div className="banner" role="note" data-testid="promise-patterns-banner">
                  <strong>高频触发场景：</strong>{patterns.data.summary_line}
                </div>
              )}
              {tab === 'promises' && res.data.data && (
                <PromiseDetailList data={res.data.data} />
              )}
              {res.data.text && (
                <Card title="全文" meta={`= CLI ${cur.cli || (tab === 'morning' || tab === 'evening' ? `steward --slot ${tab}` : tab)}`}>
                  <Prose source={res.data.text} />
                </Card>
              )}
            </>
          )}
      </div>
    </>
  )
}
