import { useEffect, useState } from 'react'
import { Sparkles } from 'lucide-react'
import { api } from '../api'
import type { Model, SavedSchema, Workflow, WorkflowRun } from '../types'
import { ScheduleBuilder, describeCron } from './ScheduleBuilder'
import { SubStepEditor } from './SubStepEditor'
import { PathField } from './PathPicker'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'

type BuilderField = { name: string; type: string; required: boolean }

function fieldsToSchema(fields: BuilderField[]): Record<string, unknown> {
  const properties: Record<string, unknown> = {}
  const required: string[] = []
  for (const f of fields) {
    if (!f.name.trim()) continue
    properties[f.name] = { type: f.type }
    if (f.required) required.push(f.name)
  }
  return { type: 'object', properties, ...(required.length ? { required } : {}) }
}

type StepType = 'ai' | 'council' | 'code' | 'tool' | 'map' | 'loop'
type EditStep = {
  type: StepType
  label: string
  config: Record<string, any>
  schemaText: string
}

const BLANK: Record<string, EditStep> = {
  ai: { type: 'ai', label: 'analyze', config: { model_id: '', instruction: '' }, schemaText: '' },
  council: { type: 'council', label: 'panel', config: { members: [], judge: '', instruction: '' }, schemaText: '' },
  code: { type: 'code', label: 'transform', config: { source: 'def run(data):\n    return data' }, schemaText: '' },
  tool: { type: 'tool', label: 'read', config: { tool: 'read_file', params: { path: '' } }, schemaText: '' },
  map: { type: 'map', label: 'for each', config: { over: 'files', step: { type: 'ai', config: { model_id: '', instruction: '' }, schemaText: '' } }, schemaText: '' },
  loop: { type: 'loop', label: 'refine', config: { model_id: '', instruction: '', judge: '', criteria: '', max_rounds: 3 }, schemaText: '' },
}

const shortModel = (id: string) => (id || '').split('/').pop()?.split(':')[0] || ''
function stepSummary(s: EditStep): string {
  if (s.type === 'ai') return [shortModel(s.config.model_id), (s.config.instruction || '').slice(0, 36)].filter(Boolean).join(' · ')
  if (s.type === 'council') return `${(s.config.members || []).length} models · judge ${shortModel(s.config.judge)}`
  if (s.type === 'code') return 'Python function'
  if (s.type === 'tool') return `${s.config.tool || 'tool'} ${((s.config.params?.path || '').split('/').pop()) || ''}`
  if (s.type === 'map') return `for each ${s.config.over || '?'} → ${s.config.step?.type || '?'}`
  if (s.type === 'loop') return `refine ≤${s.config.max_rounds || 3}× · judge ${shortModel(s.config.judge || s.config.model_id)}`
  return ''
}

export function WorkflowsPage() {
  const [list, setList] = useState<Workflow[]>([])
  const [models, setModels] = useState<Model[]>([])
  const [sel, setSel] = useState<{ id: number; name: string; schedule: string } | null>(null)
  const [steps, setSteps] = useState<EditStep[]>([])
  const [runs, setRuns] = useState<WorkflowRun[]>([])
  const [lastRun, setLastRun] = useState<WorkflowRun | null>(null)
  const [runId, setRunId] = useState<number | null>(null)
  const [selectedStep, setSelectedStep] = useState<number | null>(null)
  const [showSchedule, setShowSchedule] = useState(false)
  const [savedSchemas, setSavedSchemas] = useState<SavedSchema[]>([])
  const [builder, setBuilder] = useState<BuilderField[]>([])
  const [busy, setBusy] = useState('')
  const [msg, setMsg] = useState<string | null>(null)
  const [showPlan, setShowPlan] = useState(false)
  const [planGoal, setPlanGoal] = useState('')
  const [planModel, setPlanModel] = useState('')

  useEffect(() => {
    void api.workflows().then(setList)
    void api.models().then((m) => setModels(m.filter((x) => x.available)))
    void api.schemas().then(setSavedSchemas)
  }, [])

  // Reset the field builder when switching steps.
  useEffect(() => { setBuilder([]) }, [selectedStep])

  // Tick once a second while a run is active so the live step timer advances.
  const [, setTick] = useState(0)
  useEffect(() => {
    if (busy !== 'run') return
    const t = setInterval(() => setTick((n) => n + 1), 1000)
    return () => clearInterval(t)
  }, [busy])

  async function open(id: number) {
    const wf = await api.getWorkflow(id)
    setSel({ id: wf.id, name: wf.name, schedule: wf.schedule ?? '' })
    setSteps(wf.steps.map((s) => {
      let config: Record<string, any> = { ...s.config }
      if (s.type === 'map' && config.step) {
        const ss = config.step
        config = { ...config, step: { type: ss.type, label: ss.label, config: ss.config || {}, schemaText: ss.output_schema ? JSON.stringify(ss.output_schema, null, 2) : '' } }
      }
      return {
        type: s.type, label: s.label ?? '', config,
        schemaText: s.output_schema ? JSON.stringify(s.output_schema, null, 2) : '',
      }
    }))
    setSelectedStep(wf.steps.length ? 0 : null)
    setLastRun(null); setMsg(null)
    setRuns(await api.workflowRuns(id))
  }

  async function newWorkflow() {
    const wf = await api.createWorkflow({ name: 'New workflow', steps: [] })
    setList(await api.workflows())
    void open(wf.id)
  }

  async function buildWithAI() {
    const goal = planGoal.trim()
    const model = planModel || models[0]?.id
    if (!goal || !model) return
    setBusy('plan'); setMsg(null)
    try {
      const draft = await api.planWorkflow(goal, model)
      const wf = await api.createWorkflow({ name: draft.name, steps: draft.steps })
      setList(await api.workflows())
      await open(wf.id)
      setShowPlan(false); setPlanGoal('')
      setMsg('Drafted by AI — review each step, then Run.')
    } catch (e) {
      setMsg(`⚠ ${(e as Error).message}`)
    } finally { setBusy('') }
  }

  async function removeWorkflow(id: number) {
    if (!confirm('Delete this workflow?')) return
    await api.deleteWorkflow(id)
    if (sel?.id === id) { setSel(null); setSteps([]) }
    setList(await api.workflows())
  }

  const patchStep = (i: number, p: Partial<EditStep>) =>
    setSteps((s) => s.map((st, j) => (j === i ? { ...st, ...p } : st)))
  const patchConfig = (i: number, p: Record<string, any>) =>
    setSteps((s) => s.map((st, j) => (j === i ? { ...st, config: { ...st.config, ...p } } : st)))
  const addStep = (type: StepType) =>
    setSteps((s) => [...s, JSON.parse(JSON.stringify(BLANK[type]))])
  const addAndSelect = (type: StepType) => {
    setSelectedStep(steps.length)  // the new step's index
    addStep(type)
  }

  function loadSchema(id: string) {
    if (selectedStep === null || !id) return
    const sc = savedSchemas.find((x) => String(x.id) === id)
    if (sc) patchStep(selectedStep, { schemaText: JSON.stringify(sc.schema, null, 2) })
  }
  async function saveSchemaAs() {
    if (selectedStep === null) return
    const txt = steps[selectedStep].schemaText.trim()
    let parsed
    try { parsed = JSON.parse(txt) } catch { setMsg('⚠ Build or paste a valid JSON schema first.'); return }
    const name = window.prompt('Save this schema as:')?.trim()
    if (!name) return
    await api.createSchema(name, parsed)
    setSavedSchemas(await api.schemas())
    setMsg(`Saved schema "${name}" — reusable in any step.`)
  }
  function applyBuilder() {
    if (selectedStep === null) return
    patchStep(selectedStep, { schemaText: JSON.stringify(fieldsToSchema(builder), null, 2) })
  }
  const removeStep = (i: number) => setSteps((s) => s.filter((_, j) => j !== i))
  const moveStep = (i: number, d: number) =>
    setSteps((s) => {
      const n = [...s]; const j = i + d
      if (j < 0 || j >= n.length) return s
      ;[n[i], n[j]] = [n[j], n[i]]; return n
    })

  // Persist without touching `busy` — so run() can keep busy='run' across save+run.
  async function persist(): Promise<boolean> {
    if (!sel) return false
    const parseSchema = (txt: string, where: string) => {
      if (!txt || !txt.trim()) return null
      try { return JSON.parse(txt) } catch { throw new Error(`${where}: output schema is not valid JSON`) }
    }
    const payload = steps.map((s) => {
      let config = s.config
      if (s.type === 'map' && config.step) {
        const ss = config.step  // a mini-EditStep with schemaText
        config = {
          over: config.over,
          step: { type: ss.type, label: ss.label, config: ss.config, output_schema: parseSchema(ss.schemaText, `Map sub-step`) },
        }
      }
      return { type: s.type, label: s.label, config, output_schema: parseSchema(s.schemaText, `Step "${s.label}"`) }
    })
    await api.updateWorkflow(sel.id, { name: sel.name, schedule: sel.schedule || null, steps: payload as any })
    setList(await api.workflows())
    return true
  }

  async function save() {
    setMsg(null); setBusy('save')
    try { await persist(); setMsg('Saved.') }
    catch (e) { setMsg(`⚠ ${(e as Error).message}`) }
    finally { setBusy('') }
  }

  async function run() {
    if (!sel) return
    setMsg(null); setLastRun(null); setBusy('run')  // busy stays 'run' the whole time -> Stop shows
    try {
      await persist()
      // Start in the background, then poll — workflows can take minutes on cold
      // local models. We update on every poll so steps appear live.
      let r = await api.runWorkflow(sel.id)
      setRunId(r.id); setLastRun(r)
      while (r.status === 'running') {
        await new Promise((res) => setTimeout(res, 1500))
        r = await api.getRun(r.id)
        setLastRun(r)
      }
      setRuns(await api.workflowRuns(sel.id))
    } catch (e) {
      setMsg(`⚠ ${(e as Error).message}`)
    } finally { setBusy(''); setRunId(null) }
  }

  function stop() {
    if (runId) void api.cancelRun(runId)
  }

  async function openRun(id: number) {
    setLastRun(await api.getRun(id))  // load a past run's full step log into the viewer
  }
  async function deleteRunRow(id: number) {
    await api.deleteRun(id)
    if (lastRun?.id === id) setLastRun(null)
    if (sel) setRuns(await api.workflowRuns(sel.id))
  }

  return (
    <div className="wf-page">
      <aside className="wf-list">
        <button className="new-chat" onClick={newWorkflow}>+ New workflow</button>
        <button className="wf-ai-btn" onClick={() => setShowPlan(true)}>✨ Build with AI</button>
        <Dialog open={showPlan} onOpenChange={setShowPlan}>
          <DialogContent className="sm:max-w-lg">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2"><Sparkles className="size-4 text-primary" /> Build a workflow with AI</DialogTitle>
              <DialogDescription>Describe the task — a model drafts the steps for you to review and run.</DialogDescription>
            </DialogHeader>
            <div className="space-y-3 py-1">
              <Textarea
                rows={4}
                placeholder="Describe the workflow, e.g. 'Read a CSV, summarize trends with AI, write a report.'"
                value={planGoal}
                onChange={(e) => setPlanGoal(e.target.value)}
              />
              <Select value={planModel || models[0]?.id || undefined} onValueChange={setPlanModel}>
                <SelectTrigger><SelectValue placeholder="Pick a model" /></SelectTrigger>
                <SelectContent>
                  {models.map((m) => <SelectItem key={m.id} value={m.id}>{m.label}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setShowPlan(false)}>Cancel</Button>
              <Button disabled={busy === 'plan' || !planGoal.trim()} onClick={() => void buildWithAI()}>
                {busy === 'plan' ? 'Drafting…' : 'Generate workflow'}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
        {list.length === 0 && <p className="empty-hint">No workflows yet.</p>}
        {list.map((w) => (
          <div key={w.id} className={`conv-item ${sel?.id === w.id ? 'active' : ''}`} onClick={() => open(w.id)}>
            <span className="conv-title">{w.name}{w.schedule ? ` · ⏱ ${w.schedule}` : ''}</span>
            <button className="conv-del" onClick={(e) => { e.stopPropagation(); removeWorkflow(w.id) }}>×</button>
          </div>
        ))}
      </aside>

      <main className="wf-editor">
        {!sel ? (
          <div className="welcome"><h1>Workflows</h1><p>Chain AI, code, and file steps with typed JSON between them. Create one to start.</p></div>
        ) : (
          <>
            <div className="wf-head">
              <input className="wf-name" value={sel.name} onChange={(e) => setSel({ ...sel, name: e.target.value })} />
              <button className="ghost wf-sched-btn" onClick={() => setShowSchedule(true)} title="Schedule">⏱ {describeCron(sel.schedule)}</button>
              <button className="ghost" onClick={save} disabled={busy !== ''}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
              {busy === 'run'
                ? <button className="danger" onClick={stop}>■ Stop</button>
                : <button className="primary" onClick={run} disabled={busy !== ''}>▶ Run now</button>}
            </div>
            {msg && <div className={`wf-msg ${msg.startsWith('⚠') ? 'bad' : 'ok'}`}>{msg}</div>}

            <div className="wf-canvas">
              {steps.map((s, i) => {
                const rstate = (lastRun?.log ?? [])[i]?.status ?? ''
                return (
                  <div key={i} className="wf-card-wrap">
                    {i > 0 && <span className="wf-arrow">→</span>}
                    <button className={`wf-card ${selectedStep === i ? 'sel' : ''} ${rstate ? 'run-' + rstate : ''}`}
                      onClick={() => setSelectedStep(i)}>
                      <div className="wf-card-top">
                        <span className="wf-step-no">{i + 1}</span>
                        <span className="wf-card-type">{s.type}</span>
                        {rstate && <span className="wf-card-status">{rstate === 'running' ? '◌' : rstate === 'done' ? '✓' : '⚠'}</span>}
                      </div>
                      <div className="wf-card-label">{s.label || s.type}</div>
                      <div className="wf-card-sum">{stepSummary(s)}</div>
                    </button>
                  </div>
                )
              })}
              <div className="wf-add-card">
                <span className="muted">add step</span>
                <div className="wf-add-btns">
                  <button onClick={() => addAndSelect('ai')}>+ AI</button>
                  <button onClick={() => addAndSelect('council')}>+ Council</button>
                  <button onClick={() => addAndSelect('code')}>+ Code</button>
                  <button onClick={() => addAndSelect('tool')}>+ Tool</button>
                  <button onClick={() => addAndSelect('map')}>+ Map</button>
                  <button onClick={() => addAndSelect('loop')}>+ Loop</button>
                </div>
              </div>
            </div>

            {selectedStep !== null && steps[selectedStep] && (() => {
              const i = selectedStep
              const s = steps[i]
              return (
                <div className="wf-detail">
                  <div className="wf-step-head">
                    <span className="wf-step-no">{i + 1}</span>
                    <select value={s.type} onChange={(e) => patchStep(i, JSON.parse(JSON.stringify(BLANK[e.target.value])))}>
                      <option value="ai">AI</option><option value="council">Council</option><option value="code">Code</option><option value="tool">Tool</option><option value="map">Map</option><option value="loop">Loop</option>
                    </select>
                    <input className="wf-step-label" value={s.label} placeholder="label" onChange={(e) => patchStep(i, { label: e.target.value })} />
                    <span className="wf-step-actions">
                      <button onClick={() => { moveStep(i, -1); if (i > 0) setSelectedStep(i - 1) }} title="move left">←</button>
                      <button onClick={() => { moveStep(i, 1); if (i < steps.length - 1) setSelectedStep(i + 1) }} title="move right">→</button>
                      <button className="danger" onClick={() => { removeStep(i); setSelectedStep(null) }} title="remove">×</button>
                    </span>
                  </div>

                  {s.type === 'ai' && (
                    <>
                      <select value={s.config.model_id || ''} onChange={(e) => patchConfig(i, { model_id: e.target.value })}>
                        <option value="">pick a model…</option>
                        {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                      </select>
                      <textarea rows={3} placeholder="instruction for the AI" value={s.config.instruction || ''}
                        onChange={(e) => patchConfig(i, { instruction: e.target.value })} />
                      <input placeholder="attach image(s) from field (vision, optional) e.g. path" value={s.config.images_from || ''}
                        onChange={(e) => patchConfig(i, { images_from: e.target.value })} />
                    </>
                  )}
                  {s.type === 'council' && (
                    <>
                      <div className="cc-members">
                        {models.map((m) => {
                          const on = (s.config.members || []).includes(m.id)
                          return (
                            <label key={m.id} className={`cc-chip ${on ? 'on' : ''}`}>
                              <input type="checkbox" checked={on} onChange={() => {
                                const cur: string[] = s.config.members || []
                                patchConfig(i, { members: on ? cur.filter((x) => x !== m.id) : [...cur, m.id] })
                              }} />
                              {m.label}
                            </label>
                          )
                        })}
                      </div>
                      <select value={s.config.judge || ''} onChange={(e) => patchConfig(i, { judge: e.target.value })}>
                        <option value="">judge model…</option>
                        {models.map((m) => <option key={m.id} value={m.id}>judge: {m.label}</option>)}
                      </select>
                      <textarea rows={3} placeholder="instruction for the panel" value={s.config.instruction || ''}
                        onChange={(e) => patchConfig(i, { instruction: e.target.value })} />
                      <input placeholder="attach image(s) from field (vision, optional) e.g. path" value={s.config.images_from || ''}
                        onChange={(e) => patchConfig(i, { images_from: e.target.value })} />
                    </>
                  )}
                  {s.type === 'loop' && (
                    <>
                      <select value={s.config.model_id || ''} onChange={(e) => patchConfig(i, { model_id: e.target.value })}>
                        <option value="">generator model…</option>
                        {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                      </select>
                      <textarea rows={3} placeholder="instruction (what to produce)" value={s.config.instruction || ''}
                        onChange={(e) => patchConfig(i, { instruction: e.target.value })} />
                      <textarea rows={2} placeholder="quality criteria the judge checks" value={s.config.criteria || ''}
                        onChange={(e) => patchConfig(i, { criteria: e.target.value })} />
                      <select value={s.config.judge || ''} onChange={(e) => patchConfig(i, { judge: e.target.value })}>
                        <option value="">judge model (default: generator)…</option>
                        {models.map((m) => <option key={m.id} value={m.id}>judge: {m.label}</option>)}
                      </select>
                      <input type="number" min={1} max={6} placeholder="max rounds" value={s.config.max_rounds ?? 3}
                        onChange={(e) => patchConfig(i, { max_rounds: Number(e.target.value) })} />
                    </>
                  )}
                  {s.type === 'code' && (
                    <textarea rows={6} className="wf-code" value={s.config.source || ''}
                      onChange={(e) => patchConfig(i, { source: e.target.value })} />
                  )}
                  {s.type === 'tool' && (
                    <div className="wf-tool">
                      <select value={s.config.tool || 'read_file'} onChange={(e) => patchConfig(i, { tool: e.target.value })}>
                        <option value="read_file">read_file</option><option value="write_file">write_file</option><option value="list_dir">list_dir</option>
                      </select>
                      <PathField value={s.config.params?.path || ''} mode={s.config.tool === 'list_dir' ? 'dir' : 'file'}
                        placeholder={s.config.tool === 'list_dir' ? '/path/to/folder' : '/path/to/file'}
                        onChange={(v) => patchConfig(i, { params: { ...s.config.params, path: v } })} />
                      {s.config.tool === 'list_dir' && (
                        <input placeholder="glob filter (optional, e.g. *.jpg)" value={s.config.params?.pattern || ''}
                          onChange={(e) => patchConfig(i, { params: { ...s.config.params, pattern: e.target.value } })} />
                      )}
                    </div>
                  )}
                  {s.type === 'map' && (
                    <div className="wf-map">
                      <label className="wf-map-over">for each item in
                        <input placeholder="field (e.g. files)" value={s.config.over || ''}
                          onChange={(e) => patchConfig(i, { over: e.target.value })} />
                      </label>
                      <span className="muted">run this on every item:</span>
                      <SubStepEditor step={s.config.step} models={models}
                        onChange={(ns) => patchConfig(i, { step: ns })} />
                    </div>
                  )}

                  <details className="wf-schema">
                    <summary>output schema (optional, recommended)</summary>
                    <div className="wf-schema-tools">
                      <select value="" onChange={(e) => { loadSchema(e.target.value); e.currentTarget.value = '' }}>
                        <option value="">load saved schema…</option>
                        {savedSchemas.map((sc) => <option key={sc.id} value={sc.id}>{sc.name}</option>)}
                      </select>
                      <button type="button" onClick={saveSchemaAs}>Save as…</button>
                    </div>
                    <div className="wf-builder">
                      <span className="muted">build fields:</span>
                      {builder.map((f, k) => (
                        <div key={k} className="wf-builder-row">
                          <input placeholder="field name" value={f.name}
                            onChange={(e) => setBuilder((b) => b.map((x, j) => (j === k ? { ...x, name: e.target.value } : x)))} />
                          <select value={f.type} onChange={(e) => setBuilder((b) => b.map((x, j) => (j === k ? { ...x, type: e.target.value } : x)))}>
                            {['string', 'number', 'boolean', 'array', 'object'].map((t) => <option key={t} value={t}>{t}</option>)}
                          </select>
                          <label className="wf-req"><input type="checkbox" checked={f.required}
                            onChange={(e) => setBuilder((b) => b.map((x, j) => (j === k ? { ...x, required: e.target.checked } : x)))} /> req</label>
                          <button type="button" onClick={() => setBuilder((b) => b.filter((_, j) => j !== k))}>×</button>
                        </div>
                      ))}
                      <div className="wf-builder-actions">
                        <button type="button" onClick={() => setBuilder((b) => [...b, { name: '', type: 'string', required: true }])}>+ field</button>
                        <button type="button" onClick={applyBuilder} disabled={!builder.length}>build schema ↓</button>
                      </div>
                    </div>
                    <textarea rows={4} placeholder='{"type":"object","properties":{...},"required":[...]}'
                      value={s.schemaText} onChange={(e) => patchStep(i, { schemaText: e.target.value })} />
                  </details>
                </div>
              )
            })()}

            {(lastRun || busy === 'run') && (
              <div className={`wf-run ${lastRun?.status ?? 'running'}`}>
                <h3>
                  {lastRun?.id ? `Run #${lastRun.id}` : 'Run'} · {lastRun?.status ?? 'starting…'}
                  {lastRun?.started_at ? ` · ${new Date(lastRun.started_at * 1000).toLocaleString()}` : ''}
                  {lastRun?.error && lastRun.status !== 'cancelled' ? ` — ${lastRun.error}` : ''}
                </h3>
                {steps.map((s, i) => {
                  const entry = (lastRun?.log ?? [])[i]
                  const state = entry?.status ?? 'pending'
                  const timing = !entry ? '' : state === 'running'
                    ? `${Math.max(0, Math.round(Date.now() / 1000 - (entry.started_at ?? 0)))}s`
                    : entry.duration != null ? `${entry.duration}s` : ''
                  return (
                    <div key={i} className={`wf-run-step run-${state}`}>
                      <b>{i + 1}. {s.label || s.type}</b>{' '}
                      <span className="run-badge">
                        {state === 'running' ? `◌ running · ${timing}`
                          : state === 'pending' ? 'pending'
                          : `${state}${timing ? ` · ${timing}` : ''}`}
                      </span>
                      {entry && (entry.error || entry.output !== undefined) &&
                        <pre>{entry.error ? `⚠ ${entry.error}` : JSON.stringify(entry.output, null, 2)}</pre>}
                    </div>
                  )
                })}
              </div>
            )}

            {runs.length > 0 && (
              <div className="wf-history">
                <h4>Recent runs <span className="muted">(click to inspect)</span></h4>
                {runs.map((r) => (
                  <div key={r.id} className={`wf-history-row ${lastRun?.id === r.id ? 'viewing' : ''}`}>
                    <button className="wf-history-open" onClick={() => openRun(r.id)}>
                      <span className={`fit-badge fit-${r.status === 'ok' ? 'ok' : r.status === 'running' ? 'tight' : 'over'}`}>{r.status}</span>
                      <span className="muted">
                        run #{r.id}
                        {r.started_at ? ` · ${new Date(r.started_at * 1000).toLocaleTimeString()}` : ''}
                        {r.finished_at && r.started_at ? ` · ${Math.round(r.finished_at - r.started_at)}s` : ''}
                        {r.error ? ` · ${r.error}` : ''}
                      </span>
                    </button>
                    <button className="wf-history-del" title="Delete run" onClick={() => deleteRunRow(r.id)}>×</button>
                  </div>
                ))}
              </div>
            )}

            {showSchedule && (
              <div className="modal-backdrop" onClick={() => setShowSchedule(false)}>
                <div className="modal" onClick={(e) => e.stopPropagation()}>
                  <h2>Schedule</h2>
                  <p className="muted">When should this workflow run automatically? (Remember to Save after.)</p>
                  <ScheduleBuilder key={sel.id} value={sel.schedule} onChange={(c) => setSel({ ...sel, schedule: c })} />
                  <div className="modal-actions">
                    <button onClick={() => setShowSchedule(false)}>Done</button>
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </main>
    </div>
  )
}
