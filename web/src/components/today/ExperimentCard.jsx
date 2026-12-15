// P7.5：今日实验提案 + 最小目标集；WriteFlow 确认后才生效。
import { WriteFlow } from '../WriteFlow'

export function ExperimentCard({ data, health, toast }) {
  if (!data) return null
  const proposals = data.proposals || []
  const active = data.active || []
  const minimal = data.minimal || {}
  const goals = minimal.goals || []
  const empty = !proposals.length && !active.length && !goals.length
  if (empty) return null

  return (
    <section className="card review-strip" aria-label="行为实验">
      <div className="card-h">
        <h2>行为实验{data.date ? ` · ${data.date}` : ''}</h2>
      </div>
      {active.length > 0 && (
        <>
          <p className="hint">进行中</p>
          <ul className="tday-list" aria-label="进行中实验">
            {active.map((e) => (
              <li key={e.id} className="tday-row">
                <span className="tday-label">{e.title}</span>
                <span className="muted">{e.metric}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {proposals.map((p) => (
        <div key={`${p.metric}-${p.title}`} className="tday-row" style={{ display: 'block' }}>
          <div className="tday-label"><strong>{p.title}</strong></div>
          <p className="hint">{p.rationale || `${p.metric} / ${p.direction}`}</p>
          <WriteFlow
            action="experiment-adopt"
            body={{ proposal: p, activate: true, date: data.date }}
            health={health}
            toast={toast}
            title="采纳并激活"
            desc="确认后写入 experiments 为 active（不超过 3 个并行）"
            name={`采纳实验 ${p.metric}`}
            renderPreview={(prev) => (
              <p className="hint">
                {prev?.title} · {prev?.metric} · {prev?.start_date}→{prev?.end_date}
                {prev?.will_activate ? ' · 将激活' : ''}
              </p>
            )}
          />
        </div>
      ))}
      {minimal.triggered && goals.length > 0 && (
        <>
          <p className="hint">最小目标集 · {(minimal.reasons || []).join('；')}</p>
          <ul className="tday-list">
            {goals.map((g) => (
              <li key={g.id} className="tday-row">
                <span className="tday-label">{g.title}</span>
              </li>
            ))}
          </ul>
          <WriteFlow
            action="minimal-plan-adopt"
            body={{ goals, reasons: minimal.reasons || [], date: data.date }}
            health={health}
            toast={toast}
            title="采纳最小目标"
            desc="仅记录采纳，不改评分"
            name="采纳最小目标集"
            renderPreview={(prev) => (
              <p className="hint">{(prev?.goals || []).map((g) => g.title).join('；')}</p>
            )}
          />
        </>
      )}
      <p className="hint">{data.note || '实验需确认后才会生效。'}</p>
    </section>
  )
}
