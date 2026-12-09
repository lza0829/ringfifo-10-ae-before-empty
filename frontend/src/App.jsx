import { useCallback, useEffect, useMemo, useState } from 'react'

const tabs = ['队册廊', '水位牌', '入队席', '出队席', '波迹屏', '综合哨', '演阵表', '机况条']

async function api(path, opts) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const t = await res.text()
    throw new Error(t || res.statusText)
  }
  return res.json()
}

function Badge({ ok, text }) {
  return <span className={`badge ${ok ? 'ok' : 'bad'}`}>{text}</span>
}

function LevelGauge({ level, depth = 32 }) {
  const pct = Math.max(0, Math.min(100, ((Number(level) || 0) / depth) * 100))
  return (
    <div className="gauge-wrap">
      <div className="label">水位柱</div>
      <div className="gauge" aria-hidden="true">
        <div className="gauge-fill" style={{ height: `${pct}%` }} />
      </div>
      <div className="gauge-meta">{level ?? '-'} / {depth}</div>
    </div>
  )
}

function AePanel({ report, round }) {
  const segs = report?.分档 ? Object.values(report.分档) : []
  if (!segs.length) return null
  return (
    <div className="ae-panel">
      <div className="ae-panel-head">
        <h3>几乎空先于空 · 同轮核对</h3>
        {round && <span className="round-chip">{round}</span>}
        <Badge ok={!!report.通过} text={report.通过 ? '三档时序全绿' : '存在红态'} />
      </div>
      <p className="note">{report.口径}</p>
      <div className="ae-cards">
        {segs.map((s) => {
          const lead = s.先行核对 || {}
          const lp = lead.线点拍
          return (
            <article key={s.编号} className={`ae-card ${s.通过 ? 'ok' : 'bad'}`}>
              <header>
                <strong>〔{s.编号}〕{s.队名}</strong>
                <Badge ok={!!s.通过} text={s.通过 ? '核对过' : '红态'} />
              </header>
              <dl>
                <dt>几乎空线</dt>
                <dd>{s.几乎空线}（深度 {s.深度}）</dd>
                <dt>线点拍</dt>
                <dd>
                  {lp ? `节拍 ${lp.节拍} · 水位 ${lp.水位} · 几乎空=${lp.几乎空} 空=${lp.空}` : '缺失'}
                </dd>
                <dt>先行拍数</dt>
                <dd className={lead.先行拍数 >= 1 ? 'ok-text' : 'bad-text'}>{lead.先行拍数 ?? 0} 拍</dd>
                <dt>首几乎空 → 首空</dt>
                <dd>
                  {lead.首次几乎空节拍 ?? '-'} → {lead.首次空节拍 ?? '-'}
                  {lead.几乎空先于空 ? '（先于空）' : '（未先于空）'}
                </dd>
              </dl>
              {!s.通过 && (
                <ul className="ae-reds">
                  {(s.红因 || []).map((x, i) => (
                    <li key={i}>{x}</li>
                  ))}
                </ul>
              )}
            </article>
          )
        })}
      </div>
      <table className="plain-table ae-evidence">
        <thead>
          <tr>
            <th>档 / 线值</th>
            <th>节拍</th>
            <th>水位</th>
            <th>几乎空</th>
            <th>空</th>
            <th>核对含义</th>
          </tr>
        </thead>
        <tbody>
          {segs.flatMap((s) =>
            (s.先行核对?.勾证拍 || []).map((r) => (
              <tr key={`${s.编号}-${r.节拍}`} className="ae-lead">
                <td>{s.编号}（线 {s.几乎空线}）</td>
                <td>{r.节拍}</td>
                <td>{r.水位}</td>
                <td>{r.几乎空}</td>
                <td>{r.空}</td>
                <td>几乎空=是 且 空=否 · 空为真前的先行拍</td>
              </tr>
            )),
          )}
        </tbody>
      </table>
    </div>
  )
}

export default function App() {
  const [tab, setTab] = useState('队册廊')
  const [busy, setBusy] = useState(false)
  const [flash, setFlash] = useState('')
  const [status, setStatus] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [level, setLevel] = useState(null)
  const [wave, setWave] = useState(null)
  const [limits, setLimits] = useState(null)
  const [synth, setSynth] = useState(null)
  const [drills, setDrills] = useState([])
  const [drillRows, setDrillRows] = useState([])
  const [exportText, setExportText] = useState('')

  const depthHint = useMemo(() => {
    const last = (wave?.节拍 || []).slice(-1)[0]
    if (!last) return 32
    if (last.深度档 === 0) return 8
    if (last.深度档 === 1) return 16
    return 32
  }, [wave])

  // 水位牌与波迹共用同一份 AE 核对结论（同轮），任一面加载都会带上
  const aeReport = wave?.几乎空时序 || level?.几乎空时序 || null
  const aeRound = wave?.轮次 || level?.轮次 || ''

  const refreshStatus = useCallback(async () => {
    setStatus(await api('/api/status'))
  }, [])

  const loadTab = useCallback(
    async (name) => {
      setBusy(true)
      setFlash('')
      try {
        if (name === '机况条' || name === '队册廊') await refreshStatus()
        if (name === '队册廊') setCatalog(await api('/api/catalog'))
        if (name === '水位牌' || name === '入队席' || name === '出队席') {
          setLevel(await api('/api/level'))
          setWave(await api('/api/wave'))
        }
        if (name === '波迹屏') setWave(await api('/api/wave'))
        if (name === '综合哨') {
          const r = await api('/api/limits')
          setLimits(r.门槛)
        }
        if (name === '演阵表') {
          const d = await api('/api/drills')
          setDrills(d.演阵 || [])
        }
      } catch (e) {
        setFlash(String(e.message || e))
      } finally {
        setBusy(false)
      }
    },
    [refreshStatus],
  )

  useEffect(() => {
    loadTab(tab)
  }, [tab, loadTab])

  useEffect(() => {
    refreshStatus().catch(() => {})
  }, [refreshStatus])

  async function runSim() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/sim/run', { method: 'POST' })
      const lastRow = r.仿真?.节拍?.slice(-1)[0] || null
      setLevel({
        水位: r.仿真?.末态水位,
        满: r.仿真?.末态满,
        空: r.仿真?.末态空,
        几乎空: lastRow?.几乎空 ?? null,
        几乎空时序: r.仿真?.几乎空时序,
        轮次: r.仿真?.轮次,
        时间戳: r.仿真?.时间戳,
        仿真通过: r.仿真?.通过,
        说明: r.仿真?.日志摘要,
      })
      setWave({
        节拍: r.仿真?.节拍 || [],
        摘要: r.仿真?.日志摘要,
        通过: r.仿真?.通过,
        几乎空时序: r.仿真?.几乎空时序,
        轮次: r.仿真?.轮次,
        时间戳: r.仿真?.时间戳,
      })
      setLimits(r.门槛)
      setFlash(r.仿真?.通过 ? `仿真通过 · ${r.仿真?.耗时毫秒} ms` : `仿真未过 · ${r.仿真?.日志摘要}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runSynth() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/synth/run', { method: 'POST' })
      setSynth(r.综合)
      setLimits(r.门槛)
      setFlash(r.综合?.通过 ? `综合通过 · 锁存告警 ${r.综合?.锁存告警}` : r.综合?.说明)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runDrill(code) {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/drill/run', {
        method: 'POST',
        body: JSON.stringify({ 编号: code }),
      })
      setDrillRows((prev) => [r.结果, ...prev].slice(0, 20))
      setLimits(r.门槛)
      setFlash(`${r.结果.标题} · ${r.结果.核对通过 ? '核对通过' : '未过'}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runAllDrills() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/drill/run-all', { method: 'POST' })
      setDrillRows(r.明细 || [])
      setLimits(r.门槛)
      setFlash(`整批演阵 · 未过 ${r.未过条数} · 耗时 ${r.耗时毫秒} ms`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function exportSummary() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/export/summary')
      setExportText(r.正文 || '')
      setFlash(r.整包通过 ? '摘要已导出 · 门闩全过' : '摘要已导出 · 仍有门未过')
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  const headCopy = {
    队册廊: '三套环深入册。点开水位牌看柱位，再到波迹屏对节拍。',
    水位牌: '满、空与当前水位。左侧水位柱按最近仿真末态抬升。',
    入队席: '写口激励看水位是否抬升；满时不得再涨。',
    出队席: '读口激励看水位是否回落；空时不得再降。',
    波迹屏: '仿真节拍时间线。深色板只出表格字段，不堆原始数据块。',
    综合哨: '综合锁存检查与耗时门闩。任一门红整次未完成。',
    演阵表: '内置满空与水位演阵。跑完再回综合哨核对。',
    机况条: '服务计数与工具链就绪。确认仿真器、综合器都亮。',
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand-mark">
          <h1>环队</h1>
          <span>同步环形队列观测台</span>
        </div>
        <div className="live-chips">
          <span className={`chip ${status?.仿真器就绪 ? 'on' : 'off'}`}>
            仿真器 {status?.仿真器就绪 ? '就绪' : '未就绪'}
          </span>
          <span className={`chip ${status?.综合器就绪 ? 'on' : 'off'}`}>
            综合器 {status?.综合器就绪 ? '就绪' : '未就绪'}
          </span>
          <span className="chip">仿真 {status?.仿真次数 ?? 0}</span>
          <span className="chip">综合 {status?.综合次数 ?? 0}</span>
        </div>
      </header>

      <div className="workspace">
        <nav className="rail" aria-label="观测面">
          {tabs.map((name) => (
            <button
              key={name}
              type="button"
              className={tab === name ? 'on' : ''}
              onClick={() => setTab(name)}
            >
              {name}
            </button>
          ))}
        </nav>

        <main className="stage">
          <div className="stage-head">
            <div>
              <h2>{tab}</h2>
              <p>{headCopy[tab]}</p>
            </div>
            <div className="ops">
              {(tab === '水位牌' || tab === '入队席' || tab === '出队席' || tab === '波迹屏') && (
                <button className="btn" disabled={busy} onClick={runSim}>跑仿真</button>
              )}
              {tab === '综合哨' && (
                <>
                  <button className="btn" disabled={busy} onClick={runSynth}>跑综合</button>
                  <button className="btn ghost" disabled={busy} onClick={runSim}>跑仿真</button>
                </>
              )}
              {(tab === '波迹屏' || tab === '综合哨') && (
                <button className="btn ghost" disabled={busy} onClick={exportSummary}>导出队况摘要</button>
              )}
              {tab === '演阵表' && (
                <button className="btn" disabled={busy} onClick={runAllDrills}>跑全部演阵</button>
              )}
              <button className="btn ghost" disabled={busy} onClick={() => loadTab(tab)}>刷新本面</button>
            </div>
          </div>

          {tab === '队册廊' && (
            <div className="slot-grid">
              {(catalog?.实例 || []).map((p) => (
                <article className="slot" key={p.编号}>
                  <span className="code">{p.编号}</span>
                  <strong>{p.队名}</strong>
                  <dl>
                    <dt>深度</dt><dd>{p.深度}</dd>
                    <dt>位宽</dt><dd>{p.位宽}</dd>
                    <dt>几乎满线</dt><dd>{p.几乎满线}</dd>
                    <dt>几乎空线</dt><dd>{p.几乎空线}</dd>
                  </dl>
                  <p className="note">{p.说明}</p>
                </article>
              ))}
            </div>
          )}

          {(tab === '水位牌' || tab === '入队席' || tab === '出队席') && (
            <>
            <div className="layout-split">
              <LevelGauge
                level={level?.水位}
                depth={level?.深度档 === 0 ? 8 : level?.深度档 === 1 ? 16 : level?.深度档 === 2 ? 32 : depthHint}
              />
              <div>
                <div className="meter-row">
                  <div className="meter">
                    <span className="k">水位</span>
                    <span className="v">{level?.水位 ?? '-'}</span>
                  </div>
                  <div className="meter">
                    <span className="k">{tab === '出队席' ? '空' : '满'}</span>
                    <span className="v">{tab === '出队席' ? (level?.空 ?? '-') : (level?.满 ?? '-')}</span>
                  </div>
                  <div className="meter">
                    <span className="k">几乎空{level?.当前档几乎空线 != null ? `·线${level.当前档几乎空线}` : ''}</span>
                    <span className={`v ${level?.几乎空 === '是' ? 'ae-on' : 'ae-off'}`}>
                      {level?.几乎空 ?? '-'}
                    </span>
                  </div>
                  <div className="meter">
                    <span className="k">仿真</span>
                    <span className={`v ${level?.仿真通过 ? 'ok' : 'bad'}`}>
                      {level?.仿真通过 ? '通过' : '未过/未知'}
                    </span>
                  </div>
                </div>
                <p className="round-line">
                  {aeRound
                    ? `水位牌与波迹同轮：${aeRound}${level?.时间戳 ? ` · ${level.时间戳}` : ''}`
                    : '尚未跑仿真时，打开本面会自动取最近一轮。'}
                </p>
                <p className="note">
                  {tab === '入队席' && '对照波迹屏里写使能=是的节拍，核对水位是否按入队上升。'}
                  {tab === '出队席' && '对照波迹屏里读使能=是的节拍，核对水位是否按出队下降；空为真前应先有几乎空且非空拍。'}
                  {tab === '水位牌' && (level?.说明 || '尚未跑仿真时，打开本面会自动取水位。')}
                </p>
              </div>
            </div>
            {tab === '水位牌' && <AePanel report={aeReport} round={aeRound} />}
            </>
          )}

          {tab === '波迹屏' && (
            <>
              <p className="note">
                {wave?.摘要}
                {aeRound ? ` · 同轮 ${aeRound}` : ''}
              </p>
              <AePanel report={aeReport} round={aeRound} />
              <div className="wave-board">
                <table>
                  <thead>
                    <tr>
                      <th>节拍</th>
                      <th>深度档</th>
                      <th>写</th>
                      <th>写数据</th>
                      <th>读</th>
                      <th>读数据</th>
                      <th>满</th>
                      <th>几乎满</th>
                      <th>空</th>
                      <th>几乎空</th>
                      <th>水位</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(wave?.节拍 || []).slice(-90).map((r) => (
                      <tr
                        key={`${r.节拍}-${r.深度档}-${r.写数据}-${r.读数据}`}
                        className={r.几乎空 === '是' && r.空 === '否' ? 'ae-lead' : ''}
                      >
                        <td>{r.节拍}</td>
                        <td>{r.深度档}</td>
                        <td>{r.写使能}</td>
                        <td>{r.写数据}</td>
                        <td>{r.读使能}</td>
                        <td>{r.读数据}</td>
                        <td>{r.满}</td>
                        <td>{r.几乎满}</td>
                        <td>{r.空}</td>
                        <td className={r.几乎空 === '是' ? 'ae-cell-on' : ''}>{r.几乎空}</td>
                        <td>{r.水位}</td>
                      </tr>
                    ))}
                    {!(wave?.节拍 || []).length && (
                      <tr><td colSpan={11}>尚未跑仿真，或节拍为空。</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
              {exportText && <div className="export-box">{exportText}</div>}
            </>
          )}

          {tab === '综合哨' && (
            <>
              {synth && (
                <div className="meter-row">
                  <div className="meter">
                    <span className="k">锁存告警</span>
                    <span className={`v ${synth.锁存告警 ? 'bad' : 'ok'}`}>{synth.锁存告警}</span>
                  </div>
                  <div className="meter">
                    <span className="k">综合耗时</span>
                    <span className="v">{synth.耗时毫秒} ms</span>
                  </div>
                </div>
              )}
              <table className="plain-table">
                <thead>
                  <tr>
                    <th>门闩</th>
                    <th>结果</th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  {limits &&
                    Object.entries(limits).map(([k, g]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td><Badge ok={!!g.通过} text={g.通过 ? '通过' : '未过'} /></td>
                        <td>{g.说明}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
              {exportText && <div className="export-box">{exportText}</div>}
            </>
          )}

          {tab === '演阵表' && (
            <div className="twin">
              <table className="plain-table">
                <thead>
                  <tr>
                    <th>编号</th>
                    <th>标题</th>
                    <th>期望</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {drills.map((d) => (
                    <tr key={d.编号}>
                      <td>{d.编号}</td>
                      <td>
                        <div>{d.标题}</div>
                        <div className="note">{d.说明}</div>
                      </td>
                      <td>{d.期望}</td>
                      <td>
                        <button className="btn ghost" disabled={busy} onClick={() => runDrill(d.编号)}>
                          跑演阵
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div>
                <h2 style={{ margin: '0 0 0.55rem', fontSize: '1.1rem' }}>最近结果</h2>
                {!drillRows.length && <p className="note">尚未跑演阵。</p>}
                <table className="plain-table">
                  <thead>
                    <tr>
                      <th>编号</th>
                      <th>结果</th>
                      <th>说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    {drillRows.map((r, i) => (
                      <tr key={`${r.编号}-${i}`}>
                        <td>{r.编号}</td>
                        <td><Badge ok={!!r.核对通过} text={r.核对通过 ? '通过' : '未过'} /></td>
                        <td>{r.说明}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === '机况条' && status && (
            <div className="meter-row">
              <div className="meter"><span className="k">仿真次数</span><span className="v">{status.仿真次数}</span></div>
              <div className="meter"><span className="k">综合次数</span><span className="v">{status.综合次数}</span></div>
              <div className="meter"><span className="k">演阵次数</span><span className="v">{status.演阵次数}</span></div>
              <div className="meter"><span className="k">进程异常</span><span className="v">{status.进程异常}</span></div>
              <div className="meter">
                <span className="k">仿真器</span>
                <span className={`v ${status.仿真器就绪 ? 'ok' : 'bad'}`}>
                  {status.仿真器就绪 ? '就绪' : '未就绪'}
                </span>
              </div>
              <div className="meter">
                <span className="k">综合器</span>
                <span className={`v ${status.综合器就绪 ? 'ok' : 'bad'}`}>
                  {status.综合器就绪 ? '就绪' : '未就绪'}
                </span>
              </div>
            </div>
          )}

          {flash && <p className="flash">{flash}</p>}
        </main>
      </div>
    </div>
  )
}
