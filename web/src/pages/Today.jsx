import { useEffect, useMemo, useRef, useState } from 'react'
import { api, errText, todayStr } from '../lib/api'
import { useAsync } from '../lib/useAsync'
import { WD, weekDays } from '../lib/todos'
import { Card, Empty, ErrorBox, Loading, Stat } from '../components/Common'
import { WriteFlow } from '../components/WriteFlow'
import { ReviewSteps } from '../components/ReviewSteps'
import { NewTask, Task, TodoGroups } from '../components/today/Todos'
import { PullPreview } from '../components/today/PullPreview'
import { SystemCard } from '../components/today/SystemCard'
import { TrainingDayStrip } from '../components/today/TrainingDayStrip'
import { EveningGuideStrip } from '../components/today/EveningGuideStrip'
import { ExperimentCard } from '../components/today/ExperimentCard'
import { MissingFieldsCard } from '../components/today/MissingFieldsCard'

const LIGHT = {
  green: { text: '绿灯', tone: 'green', hint: '可以收工' },
  yellow: { text: '黄灯', tone: 'amber', hint: '还差一点' },
  red: { text: '红灯', tone: 'red', hint: '未完成' },
}

export default function Today({ toast, health }) {
  const day = todayStr()
  const [refreshing, setRefreshing] = useState(false)
  const [override, setOverride] = useState(null)
  const [query, setQuery] = useState('')
  const [listFilter, setListFilter] = useState('')
  const [selectedWeekDay, setSelectedWeekDay] = useState('')
  const [nudgeDismissed, setNudgeDismissed] = useState(false)
  const [hlSeed, setHlSeed] = useState(0)
  const searchRef = useRef(null)

  useEffect(() => {
    const onKey = (e) => {
      const tag = (e.target?.tagName || '').toLowerCase()
      if (e.key === '/' && tag !== 'input' && tag !== 'textarea' && tag !== 'select') {
        e.preventDefault()
        searchRef.current?.focus()
      } else if (e.key === 'Escape' && document.activeElement === searchRef.current) {
        setQuery('')
        searchRef.current?.blur()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const today = useAsync(
    (signal) => api.today(undefined, { signal, preferCache: true }),
    [],
    { cacheKey: `today:${day}`, ttlMs: 30_000 },
  )
  // 首屏拿到缓存后后台静默刷新一次最新 ClickUp，不阻塞界面也不弹错误
  useEffect(() => {
    if (!today.data) return undefined
    let alive = true
    const ctrl = new AbortController()
    api.refreshToday(undefined, { signal: ctrl.signal }).then(
      (fresh) => {
        if (alive && fresh && !fresh.stale) setOverride(fresh)
      },
      () => {},
    )
    return () => {
      alive = false
      ctrl.abort()
    }
  }, [today.data?.fetched_at])
  const doctor = useAsync(
    (signal) => api.doctor({ signal }),
    [],
    { cacheKey: 'doctor', ttlMs: 120_000 },
  )
  const trainingDay = useAsync(
    (signal) => api.trainingDay(undefined, { signal }),
    [],
    { cacheKey: `trainingDay:${day}`, ttlMs: 30_000 },
  )
  const morning = useAsync(
    (signal) => api.steward('morning', {}, { signal }),
    [],
    { cacheKey: `morning:${day}`, ttlMs: 60_000 },
  )
  const highlight = useAsync(
    (signal) => api.wereadDailyHighlight({ date: day, seed: hlSeed }, { signal }),
    [day, hlSeed],
  )
  const evening = useAsync(
    (signal) => api.steward('evening', {}, { signal }),
    [],
    { cacheKey: `evening:${day}`, ttlMs: 120_000 },
  )
  const experiments = useAsync(
    (signal) => api.experiments(undefined, { signal }),
    [],
    { cacheKey: `experiments:${day}`, ttlMs: 30_000 },
  )
  const days = useMemo(() => weekDays(day), [day])
  const weekDone = useAsync((signal) => api.done(days[0], days[6], { signal }), [days])

  const data = override || today.data
  const writable = health && health.readonly === false

  // 写后以 ClickUp 实时回读为准：静默刷新今日列表（失败不打断，已有 toast）
  async function afterWrite() {
    try {
      setOverride(await api.refreshToday())
    } catch {
      /* 刷新失败保留当前列表；用户可点「刷新今日」 */
    }
  }

  async function refresh() {
    setRefreshing(true)
    try {
      const d = await api.refreshToday()
      setOverride(d)
      toast(d.stale ? `刷新失败，显示上次结果：${d.stale_reason}` : `已刷新 · ${d.fetched_at.slice(11, 16)}`)
    } catch (e) {
      toast(`刷新失败：${errText(e)}`)
    } finally {
      setRefreshing(false)
    }
  }

  const lists = useMemo(() => {
    if (!data) return null
    const q = query.trim().toLowerCase()
    const pick = (k) =>
      data.groups
        .filter((g) => !listFilter || g.name === listFilter)
        .flatMap((g) => g[k])
        .filter((t) => !q || t.name.toLowerCase().includes(q) || (t.list || '').toLowerCase().includes(q))
    return { overdue: pick('overdue'), in_progress: pick('in_progress'), open: pick('open'), done: pick('done') }
  }, [data, query, listFilter])

  const ready = doctor.data?.result?.day_ready
  const light = ready ? LIGHT[ready.light] : null
  const todoCount = lists ? lists.overdue.length + lists.in_progress.length + lists.open.length : null

  return (
    <>
      <header className="topbar">
        <div>
          <h1>今日看板</h1>
          <p className="subtitle">
            {day} · 星期{WD[(new Date().getDay() + 6) % 7]}
            {data && <> · ClickUp 拉取于 {data.fetched_at.slice(11, 16)}</>}
          </p>
        </div>
      </header>

      {data?.stale && (
        <div className="banner banner-warn" role="status">
          ClickUp 刷新失败（{data.stale_reason}），当前显示上次成功的结果。
        </div>
      )}

      <section className="stats" aria-label="今日摘要">
        <Stat
          label="今天要做"
          value={lists ? lists.in_progress.length + lists.open.length : '—'}
          sub={lists ? `进行中 ${lists.in_progress.length} · 另有逾期 ${lists.overdue.length}` : '加载中'}
          tone={undefined}
        />
        <Stat
          label="今日已办"
          value={lists ? lists.done.length : '—'}
          sub={data ? `含回拨 ${data.totals.rebated}` : '加载中'}
          tone="green"
        />
        <Stat
          label={`昨日收工灯${ready ? ` · ${ready.day.slice(5)}` : ''}`}
          value={light ? light.text : doctor.error ? '—' : '…'}
          sub={ready ? (ready.reasons.length ? ready.reasons[0] : light.hint) : doctor.error ? errText(doctor.error) : ''}
          tone={light?.tone}
        />
        <Stat
          label="跨日未完成"
          value={data ? data.totals.cross_day : '—'}
          sub="非今日到期的开放任务"
        />
      </section>

      {ready && ready.light !== 'green' && (
        <section className="card review-strip" aria-label="昨日复盘进度">
          <div className="card-h">
            <h2>昨日复盘还差几步</h2>
            <a className="btn-ghost btn-sm" href="#/reports?tab=ctx">去复盘 →</a>
          </div>
          <ReviewSteps ready={ready} />
        </section>
      )}

      {morning.data?.data?.nudge && !nudgeDismissed && (
        <div className="banner banner-warn" role="status" data-testid="daily-nudge-strip"
          style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <div>
            <strong>{morning.data.data.nudge.title}</strong>
            {' · '}{morning.data.data.nudge.detail}
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            {morning.data.data.nudge.action_href && (
              <a className="btn-ghost btn-sm" href={morning.data.data.nudge.action_href}>查看 →</a>
            )}
            <button type="button" className="btn-ghost btn-sm" onClick={() => setNudgeDismissed(true)} aria-label="关闭今日提醒">
              关闭
            </button>
          </div>
        </div>
      )}

      {trainingDay.data && <TrainingDayStrip status={trainingDay.data} />}
      {trainingDay.error && (
        <div className="banner banner-warn" role="status">
          训练日状态暂不可用：{errText(trainingDay.error)}
        </div>
      )}

      {evening.data && <EveningGuideStrip evening={evening.data} />}
      {evening.error && (
        <div className="banner banner-warn" role="status">
          夜间指引暂不可用：{errText(evening.error)}
        </div>
      )}

      {experiments.data && (
        <ExperimentCard data={experiments.data} health={health} toast={toast} />
      )}

      {doctor.data?.result?.data_completeness && (
        <MissingFieldsCard
          completeness={doctor.data.result.data_completeness}
          focusDay={day}
        />
      )}

      <div className="list-toolbar" role="search">
        <label className="search">
          <span aria-hidden="true">⌕</span>
          <span className="visually-hidden">搜索今日任务</span>
          <input
            ref={searchRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索今日任务（按 / 聚焦，Esc 清空）"
          />
          {query && (
            <button
              type="button"
              className="btn-ghost btn-sm"
              aria-label="清空搜索"
              onClick={() => setQuery('')}
            >
              ×
            </button>
          )}
        </label>
        {listFilter && (
          <button
            type="button"
            className="btn-ghost btn-sm"
            onClick={() => setListFilter('')}
            title="取消清单筛选"
          >
            清单：{listFilter} ×
          </button>
        )}
        <button type="button" className="btn-ghost" onClick={refresh} disabled={refreshing} aria-busy={refreshing}>
          {refreshing ? '刷新中…' : '↻ 刷新今日'}
        </button>
      </div>

      <div className="row">
        <Card title="今日待办" meta="逾期（默认折叠）· 今日到期 · 无截止">
          <div className="well">
            {today.loading && !data ? (
              <Loading label="正在拉取 ClickUp…" />
            ) : today.error && !data ? (
              <ErrorBox error={today.error} onRetry={today.reload} />
            ) : todoCount === 0 ? (
              <Empty
                action={query ? (
                  <button type="button" className="btn-ghost btn-sm" onClick={() => setQuery('')}>
                    清除搜索
                  </button>
                ) : null}
              >
                {query ? '没有匹配的任务' : '今天没有待办，轻松一点'}
              </Empty>
            ) : (
              <TodoGroups lists={lists} writable={writable} toast={toast} onChanged={afterWrite}
                query={query} />
            )}
          </div>
          <NewTask writable={writable} toast={toast} onChanged={afterWrite} groups={data?.groups} />
        </Card>

        <Card title="今日已办" meta="date_closed 归日 · 含次日早上回拨">
          <div className="well">
            {today.loading && !data ? (
              <Loading />
            ) : today.error && !data ? (
              <ErrorBox error={today.error} onRetry={today.reload} />
            ) : lists.done.length === 0 ? (
              <Empty
                action={query ? (
                  <button type="button" className="btn-ghost btn-sm" onClick={() => setQuery('')}>
                    清除搜索
                  </button>
                ) : (
                  <button type="button" className="btn-ghost btn-sm" onClick={refresh} disabled={refreshing}>
                    刷新今日
                  </button>
                )}
              >
                {query ? '没有匹配的任务' : '还没有完成的任务'}
              </Empty>
            ) : (
              <ul className="task-list" aria-label="已办任务">
                {lists.done.map((t) => <Task key={t.id} t={t} kind="done" />)}
              </ul>
            )}
          </div>
        </Card>
      </div>

      <div className="row">
        <Card title="本周节奏" meta="每日完成数（点击某日展开明细）">
          {weekDone.error ? (
            <ErrorBox error={weekDone.error} onRetry={weekDone.reload} />
          ) : (
            <>
              <ol className="week" aria-label="本周每日完成数">
                {days.map((d, i) => {
                  const rec = weekDone.data?.days.find((x) => x.date === d)
                  const n = rec?.count ?? 0
                  const isToday = d === day
                  const isFuture = d > day
                  const active = selectedWeekDay === d
                  return (
                    <li
                      key={d}
                      className={`day ${isToday ? 'sel' : ''} ${isFuture ? 'future' : ''} ${active ? 'active' : ''}`}
                    >
                      <button
                        type="button"
                        className="btn-ghost btn-sm"
                        disabled={isFuture}
                        aria-pressed={active}
                        aria-label={`星期${WD[i]} ${d}，完成 ${n} 项${isToday ? '（今天）' : ''}`}
                        onClick={() => setSelectedWeekDay(active ? '' : d)}
                        style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', width: '100%', padding: '4px 0', border: 'none', background: 'transparent' }}
                      >
                        <span className="wd">{WD[i]}</span>
                        <span className="num">{isFuture ? '·' : n}</span>
                      </button>
                    </li>
                  )
                })}
              </ol>
              {selectedWeekDay && (() => {
                const rec = weekDone.data?.days.find((x) => x.date === selectedWeekDay)
                const items = rec?.items || []
                return (
                  <div className="hint" style={{ marginTop: 8 }}>
                    <strong>{selectedWeekDay} 已完成（{items.length} 项）</strong>
                    {items.length > 0 ? (
                      <ul className="task-list" style={{ marginTop: 6 }}>
                        {items.slice(0, 15).map((it, idx) => (
                          <li key={`${it.task_id || idx}`} className="task task-done">
                            <span className="dot" aria-hidden="true" />
                            <div className="task-body">
                              <div className="title">{it.name || it.subject}</div>
                              {it.minutes ? <div className="sub">{it.minutes} min</div> : null}
                            </div>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted">当日快照暂无记录。</p>
                    )}
                  </div>
                )
              })()}
            </>
          )}
          {weekDone.data && weekDone.data.total === 0 ? (
            <>
              <p className="hint hint-warn">
                本周还没有已入库的 ClickUp 完成快照，所以每天都显示 0（不代表没做事）。
                拉取一次快照后这里才有数字；今日待办 / 已办以上方实时数据为准。
              </p>
              <WriteFlow action="clickup-pull" body={{ days: 14 }} health={health} toast={toast}
                title="拉取完成快照（clickup-pull）"
                name="拉取完成快照"
                desc="拉近 14 天已完成任务，按天预览条数；确认后整天替换 clickup_done（写库前自动备份，写后回读）。"
                confirmLabel="确认写入快照"
                canConfirm={(p) => p.closed > 0}
                onDone={() => weekDone.reload()}
                renderPreview={PullPreview} />
            </>
          ) : (
            <>
              <p className="hint">本周合计完成 {weekDone.data?.total ?? '—'} 项（来自已入库的 ClickUp 完成快照，今日数据以上方实时为准）。</p>
              <details style={{ marginTop: 8 }}>
                <summary className="muted" style={{ cursor: 'pointer', fontSize: 13 }}>更新完成快照（clickup-pull）</summary>
                <div style={{ marginTop: 8 }}>
                  <WriteFlow action="clickup-pull" body={{ days: 14 }} health={health} toast={toast}
                    title="更新完成快照（clickup-pull）"
                    name="更新完成快照"
                    desc="拉近 14 天已完成任务并更新 clickup_done 快照（写前备份，写后回读）。"
                    confirmLabel="确认写入快照"
                    canConfirm={(p) => p.closed > 0}
                    onDone={() => weekDone.reload()}
                    renderPreview={PullPreview} />
                </div>
              </details>
            </>
          )}
        </Card>

        <Card title="今日负荷" meta="点击清单可筛选上方任务">
          {data ? (
            <div className="bars">
              {data.groups.map((g) => {
                const done = g.done.length
                const todo = g.open.length + g.in_progress.length + g.overdue.length
                const total = done + todo
                const pct = total ? Math.round((done / total) * 100) : 0
                const isSelected = listFilter === g.name
                return (
                  <button
                    type="button"
                    className={`bar-row ${isSelected ? 'active' : ''}`}
                    key={g.id}
                    onClick={() => setListFilter(isSelected ? '' : g.name)}
                    aria-pressed={isSelected}
                    style={{ width: '100%', background: 'transparent', border: 'none', textAlign: 'left', cursor: 'pointer', padding: '4px 0', color: 'inherit' }}
                  >
                    <span className="name">{g.name}</span>
                    <div className="track" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}
                      aria-label={`${g.name} 完成 ${done}/${total}`}>
                      <div className="fill" style={{ width: `${pct}%` }} />
                    </div>
                    <span className="bar-n">{done}/{total}</span>
                  </button>
                )
              })}
            </div>
          ) : today.error ? (
            <Empty
              action={
                <button type="button" className="btn-ghost btn-sm" onClick={today.reload}>
                  重试拉取
                </button>
              }
            >
              ClickUp 数据不可用，暂无负荷统计
            </Empty>
          ) : (
            <Loading />
          )}
          {data?.bulk_hint && <p className="hint">{data.bulk_hint}</p>}
        </Card>
      </div>

      {highlight.data?.highlight && (
        <div className="row row-full">
          <Card
            title="今日读书回顾"
            meta={`《${highlight.data.highlight.book}》`}
            actions={(
              <div style={{ display: 'flex', gap: 6 }}>
                <button type="button" className="btn-ghost btn-sm" onClick={() => setHlSeed((s) => s + 1)}>
                  换一条
                </button>
                <a className="btn-ghost btn-sm" href={`#/search?q=${encodeURIComponent(highlight.data.highlight.book)}`}>
                  同书笔记 →
                </a>
              </div>
            )}
          >
            <blockquote style={{ margin: 0, paddingLeft: 12, borderLeft: '3px solid var(--accent, #0a6b60)', lineHeight: 1.65 }}>
              {highlight.data.highlight.text}
            </blockquote>
          </Card>
        </div>
      )}

      <div className="row row-full">
        <SystemCard health={health} />
      </div>
    </>
  )
}
