import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle, ArrowLeft, ArrowRight, CheckCircle2, Clock, Loader2, Play, Plus, Search, Sparkles, Square, X,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import { cn } from '@/lib/utils'
import type {Model, RunStep, SavedSchema, ToolSpec, UsageTelemetry, Workflow, WorkflowRun, WorkflowSafety , WorkflowTemplate } from '../types'
import { ScheduleBuilder, describeCron } from './ScheduleBuilder'
import { SubStepEditor } from './SubStepEditor'
import { ModelChip } from './ParticipantPicker'
import { WorkflowToolFields } from './WorkflowToolFields'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'

const STEP_TYPES: { v: string; label: string }[] = [
  { v: 'ai', label: 'AI' }, { v: 'council', label: 'Council' }, { v: 'code', label: 'Code' },
  { v: 'tool', label: 'Tool' }, { v: 'map', label: 'Map' }, { v: 'loop', label: 'Loop' },
]

function RunStatusIcon({ status }: { status: string }) {
  if (status === 'done' || status === 'ok') return <CheckCircle2 className="size-3.5 text-emerald-400" />
  if (status === 'error') return <AlertTriangle className="size-3.5 text-red-400" />
  if (status === 'running') return <Loader2 className="size-3.5 animate-spin text-primary" />
  return <span className="size-2 rounded-full bg-muted-foreground/50" />
}

function runStatusTone(status: string) {
  if (status === 'done' || status === 'ok') return 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300'
  if (status === 'error') return 'border-red-900/60 bg-red-500/10 text-red-300'
  if (status === 'running') return 'border-primary/50 bg-primary/10 text-primary'
  if (status === 'cancelled') return 'border-amber-900/60 bg-amber-500/10 text-amber-300'
  return 'border-border bg-secondary text-muted-foreground'
}

function runOutputText(entry: RunStep) {
  if (entry.error) return entry.error
  if (entry.output === undefined) return ''
  return typeof entry.output === 'string' ? entry.output : JSON.stringify(entry.output, null, 2)
}

function UsageBadge({ usage }: { usage?: UsageTelemetry }) {
  if (!usage) return null
  const total = usage.total_tokens ?? usage.total_tokens_est
  const input = usage.input_tokens ?? usage.input_tokens_est
  const output = usage.output_tokens ?? usage.output_tokens_est
  return (
    <span
      className="rounded-full border border-border bg-secondary/70 px-2 py-0.5 text-[11px] text-muted-foreground"
      title={usage.estimated ? 'Estimated model-token usage.' : 'Provider-reported token usage.'}
    >
      {usage.estimated ? '~' : ''}{total} tokens · in {input} / out {output}
    </span>
  )
}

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
  inputSchemaText: string
  schemaText: string
}

const BLANK: Record<string, EditStep> = {
  ai: { type: 'ai', label: 'analyze', config: { model_id: '', instruction: '' }, inputSchemaText: '', schemaText: '' },
  council: { type: 'council', label: 'panel', config: { members: [], judge: '', instruction: '' }, inputSchemaText: '', schemaText: '' },
  code: { type: 'code', label: 'transform', config: { source: 'def run(data):\n    return data' }, inputSchemaText: '', schemaText: '' },
  tool: { type: 'tool', label: 'read', config: { tool: 'read_file', params: { path: '' } }, inputSchemaText: '', schemaText: '' },
  map: { type: 'map', label: 'for each', config: { over: 'files', step: { type: 'ai', config: { model_id: '', instruction: '' }, inputSchemaText: '', schemaText: '' } }, inputSchemaText: '', schemaText: '' },
  loop: { type: 'loop', label: 'refine', config: { model_id: '', instruction: '', judge: '', criteria: '', max_rounds: 3 }, inputSchemaText: '', schemaText: '' },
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

function stepHasGeneratedCode(s: EditStep | any): boolean {
  if (!s) return false
  const cfg = s.config || {}
  if (s.type === 'code' && cfg.generated_by === 'ai_planner') return true
  if (s.type === 'map' && cfg.step) return stepHasGeneratedCode(cfg.step)
  return false
}

export function WorkflowsPage() {
  const [list, setList] = useState<Workflow[]>([])
  const [models, setModels] = useState<Model[]>([])
  const [toolSpecs, setToolSpecs] = useState<ToolSpec[]>([])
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
  const [workflowQuery, setWorkflowQuery] = useState('')
  const [safety, setSafety] = useState<WorkflowSafety | null>(null)
  const [allowHostGeneratedCode, setAllowHostGeneratedCode] = useState(false)

  const [templates, setTemplates] = useState<WorkflowTemplate[]>([])
  const [installing, setInstalling] = useState<string | null>(null)

  async function installTemplate(id: string) {
    setInstalling(id)
    try {
      const wf = await api.installWorkflowTemplate(id)
      setList(await api.workflows())
      open(wf.id)
      toast.success(`Installed “${wf.name}” — edit the tool params, then run it`)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setInstalling(null)
    }
  }

  useEffect(() => {
    void api.workflows().then(setList)
    void api.workflowTemplates().then(setTemplates).catch(() => {})
    void api.models().then((m) => setModels(m.filter((x) => x.available && x.chat)))
    void api.schemas().then(setSavedSchemas)
    void api.tools().then(setToolSpecs)
    void api.workflowSafety().then(setSafety)
  }, [])

  // Reset the field builder when switching steps.
  useEffect(() => { setBuilder([]) }, [selectedStep])

  // Tick once a second while a run is active so the live step timer advances.
  const [, setTick] = useState(0)
  useEffect(() => {
    if (busy !== 'run') return
    const t = setInterval(() => { if (!document.hidden) setTick((n) => n + 1) }, 1000)
    return () => clearInterval(t)
  }, [busy])

  const filteredWorkflows = useMemo(() => {
    const q = workflowQuery.trim().toLowerCase()
    if (!q) return list
    return list.filter((w) => [w.name, w.schedule ?? ''].some((value) => value.toLowerCase().includes(q)))
  }, [list, workflowQuery])
  const hasGeneratedCode = useMemo(() => steps.some(stepHasGeneratedCode), [steps])
  const sandboxActive = Boolean(safety?.code_steps_sandboxed)
  const generatedCodeBlocked = hasGeneratedCode && !sandboxActive && !allowHostGeneratedCode

  async function open(id: number) {
    const wf = await api.getWorkflow(id)
    setSel({ id: wf.id, name: wf.name, schedule: wf.schedule ?? '' })
    setSteps(wf.steps.map((s) => {
      let config: Record<string, any> = { ...s.config }
      if (s.type === 'map' && config.step) {
        const ss = config.step
        config = {
          ...config,
          step: {
            type: ss.type,
            label: ss.label,
            config: ss.config || {},
            inputSchemaText: ss.input_schema ? JSON.stringify(ss.input_schema, null, 2) : '',
            schemaText: ss.output_schema ? JSON.stringify(ss.output_schema, null, 2) : '',
          },
        }
      }
      return {
        type: s.type, label: s.label ?? '', config,
        inputSchemaText: s.input_schema ? JSON.stringify(s.input_schema, null, 2) : '',
        schemaText: s.output_schema ? JSON.stringify(s.output_schema, null, 2) : '',
      }
    }))
    setSelectedStep(wf.steps.length ? 0 : null)
    setLastRun(null); setMsg(null)
    setAllowHostGeneratedCode(false)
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
      setAllowHostGeneratedCode(false)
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
      try { return JSON.parse(txt) } catch { throw new Error(`${where}: schema is not valid JSON`) }
    }
    const payload = steps.map((s) => {
      let config = s.config
      if (s.type === 'map' && config.step) {
        const ss = config.step  // a mini-EditStep with schemaText
        config = {
          over: config.over,
          step: {
            type: ss.type,
            label: ss.label,
            config: ss.config,
            input_schema: parseSchema(ss.inputSchemaText, `Map sub-step input`),
            output_schema: parseSchema(ss.schemaText, `Map sub-step output`),
          },
        }
      }
      return {
        type: s.type,
        label: s.label,
        config,
        input_schema: parseSchema(s.inputSchemaText, `Step "${s.label}" input`),
        output_schema: parseSchema(s.schemaText, `Step "${s.label}" output`),
      }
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
    if (generatedCodeBlocked) {
      setMsg('⚠ This workflow contains AI-generated code and the code sandbox is not active. Enable the sandbox or confirm host execution for this run.')
      return
    }
    setMsg(null); setLastRun(null); setBusy('run')  // busy stays 'run' the whole time -> Stop shows
    try {
      await persist()
      // Start in the background, then poll — workflows can take minutes on cold
      // local models. We update on every poll so steps appear live.
      let r = await api.runWorkflow(sel.id, { allow_host_generated_code: allowHostGeneratedCode })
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
    <div className="flex h-full w-full min-w-0">
      <aside className="flex w-[240px] shrink-0 flex-col gap-2 border-r border-border bg-card p-3 max-lg:w-[72px]">
        <Button onClick={newWorkflow} className="w-full justify-start gap-2 max-lg:justify-center max-lg:px-0" title="New workflow">
          <Plus className="size-4" /> <span className="max-lg:hidden">New workflow</span>
        </Button>
        <Button variant="secondary" onClick={() => setShowPlan(true)} className="w-full justify-start gap-2 max-lg:justify-center max-lg:px-0" title="Build with AI">
          <Sparkles className="size-4 text-primary" /> <span className="max-lg:hidden">Build with AI</span>
        </Button>
        <div className="relative max-lg:hidden">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={workflowQuery}
            onChange={(e) => setWorkflowQuery(e.target.value)}
            placeholder="Search workflows"
            aria-label="Search workflows"
            className="h-8 pl-8 text-sm"
          />
        </div>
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
              <Select value={planModel || models[0]?.id || ''} onValueChange={setPlanModel}>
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
        <div className="mt-1 flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto">
          {list.length === 0 && (
            <p className="px-2 py-2 text-sm text-muted-foreground max-lg:hidden">
              No workflows yet — start from a template below or build your own.
            </p>
          )}
          {templates.length > 0 && (
            <div className="mb-1 max-lg:hidden">
              <div className="px-2 pb-1 pt-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground/70">Templates</div>
              {templates.map((t) => (
                <div key={t.id} className="group flex items-center gap-1 rounded-md px-2 py-1.5 text-sm text-muted-foreground hover:bg-accent/60">
                  <span className="min-w-0 flex-1 truncate" title={t.description}>{t.name}</span>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-6 shrink-0 px-2 text-xs"
                    disabled={installing === t.id}
                    onClick={() => void installTemplate(t.id)}
                  >
                    {installing === t.id ? 'Installing…' : 'Install'}
                  </Button>
                </div>
              ))}
            </div>
          )}
          {list.length > 0 && filteredWorkflows.length === 0 && <p className="px-2 py-4 text-sm text-muted-foreground max-lg:hidden">No matches.</p>}
          {filteredWorkflows.map((w) => (
            <div
              key={w.id}
              onClick={() => open(w.id)}
                className={cn(
                  'group flex cursor-pointer items-center justify-between gap-1 rounded-md px-2.5 py-2 text-sm transition-colors max-lg:justify-center max-lg:px-0',
                  sel?.id === w.id ? 'bg-accent text-foreground' : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                )}
                title={w.name}
              >
                <span className={cn('hidden size-2 shrink-0 rounded-full max-lg:block', sel?.id === w.id ? 'bg-primary' : 'bg-muted-foreground/60')} />
                <span className="truncate max-lg:hidden">{w.name}{w.schedule ? ` · ⏱ ${w.schedule}` : ''}</span>
                <button
                  aria-label="Delete workflow"
                  className="shrink-0 rounded p-0.5 text-muted-foreground opacity-60 transition-opacity hover:text-red-400 hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100 max-lg:hidden"
                  onClick={(e) => { e.stopPropagation(); removeWorkflow(w.id) }}
                >
                <X className="size-3.5" />
              </button>
            </div>
          ))}
        </div>
      </aside>

      <main className="flex min-w-0 flex-1 flex-col overflow-y-auto p-6 max-lg:p-4">
        {!sel ? (
          <div className="m-auto max-w-md text-center text-muted-foreground">
            <h1 className="mb-2 text-2xl font-semibold text-foreground">Workflows</h1>
            <p className="text-sm leading-relaxed">Chain AI, code, and file steps with typed JSON between them. Create one to start.</p>
          </div>
        ) : (
          <>
            <div className="mb-4 flex flex-wrap items-center gap-2">
              <Input className="h-9 max-w-xs font-medium" value={sel.name} onChange={(e) => setSel({ ...sel, name: e.target.value })} />
              <Button variant="secondary" className="gap-1.5" onClick={() => setShowSchedule(true)} title="Schedule">
                <Clock className="size-4" /> {describeCron(sel.schedule)}
              </Button>
              <Button variant="secondary" onClick={save} disabled={busy !== ''}>{busy === 'save' ? 'Saving…' : 'Save'}</Button>
              {busy === 'run'
                ? <Button variant="destructive" className="gap-1.5" onClick={stop}><Square className="size-4" /> Stop</Button>
                : <Button className="gap-1.5" onClick={run} disabled={busy !== '' || generatedCodeBlocked}><Play className="size-4" /> Run now</Button>}
            </div>
            {(hasGeneratedCode || safety) && (
              <div className={cn(
                'mb-4 rounded-lg border px-3 py-2 text-sm',
                hasGeneratedCode && !sandboxActive
                  ? 'border-amber-900/60 bg-amber-500/10 text-amber-200'
                  : 'border-emerald-900/60 bg-emerald-950/30 text-emerald-300',
              )}>
                <div className="flex flex-wrap items-center gap-2">
                  {hasGeneratedCode && !sandboxActive ? <AlertTriangle className="size-4 shrink-0" /> : <CheckCircle2 className="size-4 shrink-0" />}
                  <span>
                    {sandboxActive
                      ? 'Workflow code steps are running in the Docker sandbox.'
                      : 'Workflow code steps run on the host unless sandboxing is enabled.'}
                    {hasGeneratedCode && ' This workflow includes AI-generated code.'}
                  </span>
                </div>
                {hasGeneratedCode && !sandboxActive && (
                  <label className="mt-2 flex items-start gap-2 text-xs leading-relaxed">
                    <input
                      type="checkbox"
                      className="mt-0.5 accent-[var(--primary)]"
                      checked={allowHostGeneratedCode}
                      onChange={(e) => setAllowHostGeneratedCode(e.target.checked)}
                    />
                    <span>I reviewed the generated Python and allow this run to execute it on the host.</span>
                  </label>
                )}
              </div>
            )}
            {msg && (
              <div className={cn('mb-4 rounded-lg border px-3 py-2 text-sm',
                msg.startsWith('⚠') ? 'border-red-900/60 bg-red-950/40 text-red-300' : 'border-emerald-900/60 bg-emerald-950/30 text-emerald-300')}>
                {msg}
              </div>
            )}

            <div className="flex items-stretch gap-1 overflow-x-auto pb-3">
              {steps.map((s, i) => {
                const rstate = (lastRun?.log ?? [])[i]?.status ?? ''
                return (
                  <div key={i} className="flex items-center gap-1">
                    {i > 0 && <span className="text-muted-foreground">→</span>}
                    <button
                      onClick={() => setSelectedStep(i)}
                      className={cn(
                        'flex w-44 shrink-0 flex-col gap-1 rounded-lg border p-3 text-left transition-colors',
                        selectedStep === i ? 'border-primary bg-primary/10' : 'border-border bg-card hover:bg-accent/60',
                      )}
                    >
                      <div className="flex items-center gap-2">
                        <span className="flex size-5 items-center justify-center rounded-full bg-secondary text-xs">{i + 1}</span>
                        <span className="text-xs uppercase tracking-wide text-muted-foreground">{s.type}</span>
                        {rstate && <span className="ml-auto"><RunStatusIcon status={rstate} /></span>}
                      </div>
                      <div className="truncate text-sm font-medium">{s.label || s.type}</div>
                      <div className="truncate text-xs text-muted-foreground">{stepSummary(s)}</div>
                    </button>
                  </div>
                )
              })}
              <div className="ml-1 flex w-44 shrink-0 flex-col gap-2 rounded-lg border border-dashed border-border p-3">
                <span className="text-xs text-muted-foreground">add step</span>
                <div className="flex flex-wrap gap-1.5">
                  {STEP_TYPES.map((t) => (
                    <Button key={t.v} size="sm" variant="secondary" className="h-7 px-2 text-xs" onClick={() => addAndSelect(t.v as StepType)}>
                      + {t.label}
                    </Button>
                  ))}
                </div>
              </div>
            </div>

            {selectedStep !== null && steps[selectedStep] && (() => {
              const i = selectedStep
              const s = steps[i]
              return (
                <div className="mt-4 flex flex-col gap-2 rounded-xl border border-border bg-card p-4">
                  <div className="flex items-center gap-2">
                    <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-secondary text-xs">{i + 1}</span>
                    <Select value={s.type} onValueChange={(v) => patchStep(i, JSON.parse(JSON.stringify(BLANK[v])))}>
                      <SelectTrigger className="h-9 w-[130px]"><SelectValue /></SelectTrigger>
                      <SelectContent>{STEP_TYPES.map((t) => <SelectItem key={t.v} value={t.v}>{t.label}</SelectItem>)}</SelectContent>
                    </Select>
                    <Input className="h-9 flex-1" value={s.label} placeholder="label" onChange={(e) => patchStep(i, { label: e.target.value })} />
                    <Button variant="ghost" size="icon" className="size-8" title="move left" onClick={() => { moveStep(i, -1); if (i > 0) setSelectedStep(i - 1) }}><ArrowLeft className="size-4" /></Button>
                    <Button variant="ghost" size="icon" className="size-8" title="move right" onClick={() => { moveStep(i, 1); if (i < steps.length - 1) setSelectedStep(i + 1) }}><ArrowRight className="size-4" /></Button>
                    <Button variant="ghost" size="icon" className="size-8 text-muted-foreground hover:text-red-400" title="remove" onClick={() => { removeStep(i); setSelectedStep(null) }}><X className="size-4" /></Button>
                  </div>

                  {s.type === 'ai' && (
                    <>
                      <Select value={s.config.model_id || ''} onValueChange={(v) => patchConfig(i, { model_id: v })}>
                        <SelectTrigger><SelectValue placeholder="pick a model…" /></SelectTrigger>
                        <SelectContent>{models.map((m) => <SelectItem key={m.id} value={m.id}>{m.label}</SelectItem>)}</SelectContent>
                      </Select>
                      <Textarea rows={3} placeholder="instruction for the AI" value={s.config.instruction || ''}
                        onChange={(e) => patchConfig(i, { instruction: e.target.value })} />
                      <Input placeholder="attach image(s) from field (vision, optional) e.g. path" value={s.config.images_from || ''}
                        onChange={(e) => patchConfig(i, { images_from: e.target.value })} />
                    </>
                  )}
                  {s.type === 'council' && (
                    <>
                      <div className="flex flex-wrap gap-1.5">
                        {models.map((m) => {
                          const on = (s.config.members || []).includes(m.id)
                          return <ModelChip key={m.id} label={m.label} on={on} onClick={() => {
                            const cur: string[] = s.config.members || []
                            patchConfig(i, { members: on ? cur.filter((x) => x !== m.id) : [...cur, m.id] })
                          }} />
                        })}
                      </div>
                      <Select value={s.config.judge || ''} onValueChange={(v) => patchConfig(i, { judge: v })}>
                        <SelectTrigger><SelectValue placeholder="judge model…" /></SelectTrigger>
                        <SelectContent>{models.map((m) => <SelectItem key={m.id} value={m.id}>judge: {m.label}</SelectItem>)}</SelectContent>
                      </Select>
                      <Textarea rows={3} placeholder="instruction for the panel" value={s.config.instruction || ''}
                        onChange={(e) => patchConfig(i, { instruction: e.target.value })} />
                      <Input placeholder="attach image(s) from field (vision, optional) e.g. path" value={s.config.images_from || ''}
                        onChange={(e) => patchConfig(i, { images_from: e.target.value })} />
                    </>
                  )}
                  {s.type === 'loop' && (
                    <>
                      <Select value={s.config.model_id || ''} onValueChange={(v) => patchConfig(i, { model_id: v })}>
                        <SelectTrigger><SelectValue placeholder="generator model…" /></SelectTrigger>
                        <SelectContent>{models.map((m) => <SelectItem key={m.id} value={m.id}>{m.label}</SelectItem>)}</SelectContent>
                      </Select>
                      <Textarea rows={3} placeholder="instruction (what to produce)" value={s.config.instruction || ''}
                        onChange={(e) => patchConfig(i, { instruction: e.target.value })} />
                      <Textarea rows={2} placeholder="quality criteria the judge checks" value={s.config.criteria || ''}
                        onChange={(e) => patchConfig(i, { criteria: e.target.value })} />
                      <Select value={s.config.judge || ''} onValueChange={(v) => patchConfig(i, { judge: v })}>
                        <SelectTrigger><SelectValue placeholder="judge model (default: generator)…" /></SelectTrigger>
                        <SelectContent>{models.map((m) => <SelectItem key={m.id} value={m.id}>judge: {m.label}</SelectItem>)}</SelectContent>
                      </Select>
                      <Input type="number" min={1} max={6} placeholder="max rounds" value={s.config.max_rounds ?? 3} className="w-32"
                        onChange={(e) => patchConfig(i, { max_rounds: Number(e.target.value) })} />
                    </>
                  )}
                  {s.type === 'code' && (
                    <>
                      {s.config.generated_by === 'ai_planner' && (
                        <div className={cn(
                          'rounded-lg border px-3 py-2 text-xs leading-relaxed',
                          sandboxActive
                            ? 'border-emerald-900/60 bg-emerald-950/30 text-emerald-300'
                            : 'border-amber-900/60 bg-amber-500/10 text-amber-200',
                        )}>
                          {sandboxActive
                            ? 'AI-planned Python will run in the Docker sandbox.'
                            : 'AI-planned Python is blocked by default while the Docker sandbox is inactive. Review it before allowing host execution.'}
                        </div>
                      )}
                      <Textarea rows={6} className="font-mono text-xs" value={s.config.source || ''}
                        onChange={(e) => patchConfig(i, { source: e.target.value })} />
                    </>
                  )}
                  {s.type === 'tool' && (
                    <WorkflowToolFields
                      config={s.config}
                      toolSpecs={toolSpecs}
                      onChange={(patch) => patchConfig(i, patch)}
                    />
                  )}
                  {s.type === 'map' && (
                    <div className="flex flex-col gap-2">
                      <label className="flex items-center gap-2 text-sm text-muted-foreground">for each item in
                        <Input placeholder="field (e.g. files)" value={s.config.over || ''} className="h-9 w-48"
                          onChange={(e) => patchConfig(i, { over: e.target.value })} />
                      </label>
                      <span className="text-sm text-muted-foreground">run this on every item:</span>
                      <SubStepEditor step={s.config.step} models={models} toolSpecs={toolSpecs}
                        onChange={(ns) => patchConfig(i, { step: ns })} />
                    </div>
                  )}

                  <details className="mt-1 rounded-lg border border-border p-3 text-sm text-muted-foreground">
                    <summary className="cursor-pointer select-none">input schema (optional)</summary>
                    <Textarea rows={4} className="mt-2 font-mono text-xs" placeholder='{"type":"object","properties":{...},"required":[...]}'
                      value={s.inputSchemaText} onChange={(e) => patchStep(i, { inputSchemaText: e.target.value })} />
                  </details>

                  <details className="mt-1 rounded-lg border border-border p-3 text-sm text-muted-foreground">
                    <summary className="cursor-pointer select-none">output schema (optional, recommended)</summary>
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <Select value="" onValueChange={(v) => loadSchema(v)}>
                        <SelectTrigger className="h-8 w-[200px]"><SelectValue placeholder="load saved schema…" /></SelectTrigger>
                        <SelectContent>{savedSchemas.map((sc) => <SelectItem key={sc.id} value={String(sc.id)}>{sc.name}</SelectItem>)}</SelectContent>
                      </Select>
                      <Button type="button" size="sm" variant="secondary" onClick={saveSchemaAs}>Save as…</Button>
                    </div>
                    <div className="mt-3 flex flex-col gap-2">
                      <span className="text-xs">build fields:</span>
                      {builder.map((f, k) => (
                        <div key={k} className="flex items-center gap-2">
                          <Input placeholder="field name" value={f.name} className="h-8 flex-1"
                            onChange={(e) => setBuilder((b) => b.map((x, j) => (j === k ? { ...x, name: e.target.value } : x)))} />
                          <Select value={f.type} onValueChange={(v) => setBuilder((b) => b.map((x, j) => (j === k ? { ...x, type: v } : x)))}>
                            <SelectTrigger className="h-8 w-[110px]"><SelectValue /></SelectTrigger>
                            <SelectContent>{['string', 'number', 'boolean', 'array', 'object'].map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}</SelectContent>
                          </Select>
                          <label className="flex items-center gap-1 text-xs"><input type="checkbox" className="accent-[var(--primary)]" checked={f.required}
                            onChange={(e) => setBuilder((b) => b.map((x, j) => (j === k ? { ...x, required: e.target.checked } : x)))} /> req</label>
                          <Button type="button" size="icon" variant="ghost" className="size-8" onClick={() => setBuilder((b) => b.filter((_, j) => j !== k))}><X className="size-4" /></Button>
                        </div>
                      ))}
                      <div className="flex gap-2">
                        <Button type="button" size="sm" variant="secondary" onClick={() => setBuilder((b) => [...b, { name: '', type: 'string', required: true }])}>+ field</Button>
                        <Button type="button" size="sm" onClick={applyBuilder} disabled={!builder.length}>build schema ↓</Button>
                      </div>
                    </div>
                    <Textarea rows={4} className="mt-2 font-mono text-xs" placeholder='{"type":"object","properties":{...},"required":[...]}'
                      value={s.schemaText} onChange={(e) => patchStep(i, { schemaText: e.target.value })} />
                  </details>
                </div>
              )
            })()}

            {(lastRun || busy === 'run') && (
              <div className={cn('mt-4 rounded-xl border p-4',
                lastRun?.status === 'ok' ? 'border-emerald-900/50'
                  : lastRun?.status === 'error' ? 'border-red-900/50'
                  : lastRun?.status === 'cancelled' ? 'border-amber-900/50' : 'border-border')}>
                <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-medium">{lastRun?.id ? `Run #${lastRun.id}` : 'Run'}</h3>
                    <div className="mt-1 text-xs text-muted-foreground">
                      {lastRun?.started_at ? new Date(lastRun.started_at * 1000).toLocaleString() : 'Starting…'}
                    </div>
                  </div>
                  <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2 py-1 text-xs capitalize', runStatusTone(lastRun?.status ?? 'running'))}>
                    <RunStatusIcon status={lastRun?.status ?? 'running'} />
                    {lastRun?.status ?? 'starting'}
                  </span>
                  <UsageBadge usage={lastRun?.usage} />
                </div>
                {lastRun?.error && lastRun.status !== 'cancelled' && (
                  <div className="mb-3 rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">
                    {lastRun.error}
                  </div>
                )}
                <div className="space-y-2">
                  {steps.map((s, i) => {
                    const entry = (lastRun?.log ?? [])[i]
                    const state = entry?.status ?? 'pending'
                    const timing = !entry ? '' : state === 'running'
                      ? `${Math.max(0, Math.round(Date.now() / 1000 - (entry.started_at ?? 0)))}s`
                      : entry.duration != null ? `${entry.duration}s` : ''
                    const output = entry ? runOutputText(entry) : ''
                    return (
                      <div key={i} className="rounded-lg border border-border bg-card p-3 text-sm">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-secondary text-xs">{i + 1}</span>
                          <RunStatusIcon status={state} />
                          <div className="min-w-0 flex-1">
                            <div className="truncate font-medium">{s.label || s.type}</div>
                            <div className="truncate text-xs text-muted-foreground">{s.type} · {stepSummary(s) || 'No summary'}</div>
                          </div>
                          <span className={cn('rounded-full border px-2 py-0.5 text-[11px] capitalize', runStatusTone(state))}>
                            {state === 'running' ? `running · ${timing}` : state === 'pending' ? 'pending' : `${state}${timing ? ` · ${timing}` : ''}`}
                          </span>
                          <UsageBadge usage={entry?.usage} />
                        </div>
                        {entry && output && (
                          <details open={Boolean(entry.error)} className="mt-3 rounded-md border border-border bg-secondary/40">
                            <summary className="cursor-pointer select-none px-3 py-2 text-xs font-medium text-muted-foreground">
                              {entry.error ? 'Error details' : 'Output'}
                            </summary>
                            <pre className={cn('max-h-72 overflow-auto border-t border-border p-3 text-xs leading-relaxed', entry.error && 'text-red-300')}>
                              {output}
                            </pre>
                          </details>
                        )}
                      </div>
                    )
                  })}
                </div>
              </div>
            )}

            {runs.length > 0 && (
              <div className="mt-4">
                <h4 className="mb-2 text-sm font-medium text-muted-foreground">Recent runs <span className="font-normal">(click to inspect)</span></h4>
                {runs.map((r) => (
                  <div key={r.id} className={cn('group flex items-center gap-1 rounded-md', lastRun?.id === r.id && 'bg-accent')}>
                    <button className="flex flex-1 items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm outline-none hover:bg-accent/60" onClick={() => openRun(r.id)}>
                      <span className={cn('rounded-full px-2 py-0.5 text-[11px] font-medium',
                        r.status === 'ok' ? 'bg-emerald-500/15 text-emerald-400' : r.status === 'running' ? 'bg-amber-500/15 text-amber-400' : 'bg-red-500/15 text-red-400')}>
                        {r.status}
                      </span>
                      <span className="text-muted-foreground">
                        run #{r.id}
                        {r.started_at ? ` · ${new Date(r.started_at * 1000).toLocaleTimeString()}` : ''}
                        {r.finished_at && r.started_at ? ` · ${Math.round(r.finished_at - r.started_at)}s` : ''}
                        {r.error ? ` · ${r.error}` : ''}
                      </span>
                      <UsageBadge usage={r.usage} />
                    </button>
                    <button aria-label="Delete run" className="shrink-0 rounded p-1 text-muted-foreground opacity-60 transition-opacity hover:text-red-400 hover:opacity-100 group-hover:opacity-100" onClick={() => deleteRunRow(r.id)}>
                      <X className="size-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <Dialog open={showSchedule} onOpenChange={setShowSchedule}>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>Schedule</DialogTitle>
                  <DialogDescription>When should this workflow run automatically? (Remember to Save after.)</DialogDescription>
                </DialogHeader>
                <div className="py-1">
                  <ScheduleBuilder key={sel.id} value={sel.schedule} onChange={(c) => setSel({ ...sel, schedule: c })} />
                </div>
                <DialogFooter>
                  <Button onClick={() => setShowSchedule(false)}>Done</Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>
          </>
        )}
      </main>
    </div>
  )
}
