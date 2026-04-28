import { useEffect, useState } from 'react'
import {
  AlertTriangle, CheckCircle2, Clock3, Database, Download, FileText, FolderOpen, Loader2,
  Paperclip, Play, Plus, Square, Wrench, X,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { downloadAgentMarkdown } from '@/lib/exportMarkdown'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { api } from '../api'
import type { AgentSession, AgentStep, Model, ToolSpec, UsageTelemetry } from '../types'
import { ModelSelector } from './ModelSelector'
import { PathPicker } from './PathPicker'

function short(model: string) {
  return model.split('/').pop()?.split(':')[0] ?? model
}

const isImage = (p: string) => /\.(png|jpe?g|gif|svg)$/i.test(p)

interface SubResult { role?: string; answer?: string; steps?: { action: string; status: string }[] }

function formatJson(value: unknown) {
  return JSON.stringify(value, null, 2)
}

function statusTone(status: string) {
  if (status === 'ok' || status === 'done') return 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300'
  if (status === 'error') return 'border-red-900/60 bg-red-500/10 text-red-300'
  if (status === 'cancelled') return 'border-amber-900/60 bg-amber-500/10 text-amber-300'
  if (status === 'await_approval') return 'border-primary/50 bg-primary/10 text-primary'
  return 'border-border bg-secondary text-muted-foreground'
}

function defaultTools(workspace: boolean, team: boolean, hasData: boolean) {
  return workspace || team || hasData
    ? ['read_file', 'list_dir', 'write_file', 'run_command', 'delegate']
    : ['read_file', 'list_dir', 'delegate']
}

function StatusIcon({ status }: { status: string }) {
  if (status === 'ok' || status === 'done') return <CheckCircle2 className="size-4 text-emerald-400" />
  if (status === 'error') return <AlertTriangle className="size-4 text-red-400" />
  if (status === 'cancelled') return <Square className="size-4 text-amber-400" />
  return <Loader2 className="size-4 animate-spin text-primary" />
}

function StatusBadge({ status }: { status: string }) {
  return (
    <Badge variant="outline" className={cn('gap-1.5 capitalize', statusTone(status))}>
      <StatusIcon status={status} />
      {status.replace('_', ' ')}
    </Badge>
  )
}

function UsageBadge({ usage }: { usage?: UsageTelemetry }) {
  if (!usage) return null
  const total = usage.total_tokens ?? usage.total_tokens_est
  const input = usage.input_tokens ?? usage.input_tokens_est
  const output = usage.output_tokens ?? usage.output_tokens_est
  return (
    <Badge
      variant="outline"
      className="border-border bg-secondary/70 text-muted-foreground"
      title={usage.estimated ? 'Estimated token usage.' : 'Provider-reported token usage.'}
    >
      {usage.estimated ? '~' : ''}{total} tokens · in {input} / out {output}
    </Badge>
  )
}

function StepRow({ s, isLast }: { s: AgentStep; isLast: boolean }) {
  const obs = s.observation as Record<string, unknown> | undefined
  const isErr = s.status === 'error'
  const sub = obs && 'role' in obs && 'steps' in obs ? (obs as SubResult) : undefined

  return (
    <div className="relative pl-7">
      {!isLast && <span className="absolute left-[7px] top-8 bottom-0 w-px bg-border" />}
      <span className={cn(
        'absolute left-0 top-4 flex size-3.5 items-center justify-center rounded-full border bg-background',
        s.status === 'done' ? 'border-emerald-400' : s.status === 'error' ? 'border-red-400' : 'border-primary',
      )} />

      <div className="rounded-lg border border-border bg-card p-3.5">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">{s.action}</span>
              <span className="text-xs text-muted-foreground">step {s.step}</span>
            </div>
            <pre className="mt-1 overflow-x-auto rounded-md bg-secondary px-2.5 py-1.5 text-xs text-muted-foreground">
              {formatJson(s.action_input)}
            </pre>
          </div>
          <div className="flex flex-wrap justify-end gap-1.5">
            <StatusBadge status={s.status} />
            <UsageBadge usage={s.usage} />
          </div>
        </div>

        {s.thought && (
          <div className="mt-3 rounded-md border border-border bg-secondary/40 p-3">
            <div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Thought</div>
            <p className="text-sm leading-relaxed text-muted-foreground">{s.thought}</p>
          </div>
        )}

        {sub && !isErr ? (
          <div className="mt-3 rounded-md border border-primary/30 bg-primary/5 p-3">
            <div className="mb-2 text-xs font-medium uppercase tracking-wide text-primary">
              {sub.role || 'Role'} sub-agent
            </div>
            <div className="flex flex-wrap gap-1.5">
              {(sub.steps ?? []).map((ss, i) => (
                <Badge key={i} variant="outline" className={cn('gap-1.5', statusTone(ss.status))}>
                  <StatusIcon status={ss.status} />
                  {ss.action}
                </Badge>
              ))}
            </div>
            {sub.answer && <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{sub.answer}</p>}
          </div>
        ) : obs !== undefined && (
          <div className="mt-3">
            <div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Observation</div>
            <pre className={cn(
              'max-h-72 overflow-auto rounded-md border border-border bg-secondary p-3 text-xs leading-relaxed',
              isErr ? 'text-red-300' : 'text-muted-foreground',
            )}>
              {formatJson(obs).slice(0, 1600)}
            </pre>
          </div>
        )}
      </div>
    </div>
  )
}

export function AgentPage() {
  const [models, setModels] = useState<Model[]>([])
  const [modelId, setModelId] = useState('')
  const [goal, setGoal] = useState('')
  const [mode, setMode] = useState<'auto' | 'approve'>('auto')
  const [workspace, setWorkspace] = useState(false)
  const [team, setTeam] = useState(false)
  const [dataFiles, setDataFiles] = useState<string[]>([])
  const [picking, setPicking] = useState(false)
  const [toolSpecs, setToolSpecs] = useState<ToolSpec[]>([])
  const [selectedTools, setSelectedTools] = useState<string[]>(defaultTools(false, false, false))
  const [toolsTouched, setToolsTouched] = useState(false)
  const [sessions, setSessions] = useState<AgentSession[]>([])
  const [current, setCurrent] = useState<AgentSession | null>(null)
  const [files, setFiles] = useState<{ path: string; size: number }[]>([])
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    void api.models().then((m) => {
      const avail = m.filter((x) => x.available && x.chat)
      setModels(avail)
      if (avail[0]) setModelId(avail[0].id)
    })
    void api.tools().then(setToolSpecs)
    void refreshSessions()
  }, [])

  useEffect(() => {
    if (!toolsTouched) setSelectedTools(defaultTools(workspace, team, dataFiles.length > 0))
  }, [workspace, team, dataFiles.length, toolsTouched])

  async function refreshSessions() {
    setSessions(await api.agentSessions())
  }

  async function loadFiles(s: AgentSession) {
    if (s.workspace) setFiles(await api.agentFiles(s.id))
    else setFiles([])
  }

  async function run() {
    if (!goal.trim() || !modelId) return
    setBusy(true); setMsg(null); setCurrent(null)
    try {
      let s = await api.runAgent({
        goal, model_id: modelId, mode,
        workspace: workspace || team || dataFiles.length > 0, team,
        data_files: dataFiles.length ? dataFiles : undefined,
        tools: selectedTools,
      })
      setCurrent(s)
      while (s.status === 'running' || s.status === 'await_approval') {
        await new Promise((r) => setTimeout(r, 1500))
        s = await api.agentSession(s.id)
        setCurrent(s)
      }
      await loadFiles(s)
      await refreshSessions()
    } catch (e) {
      setMsg(`⚠ ${(e as Error).message}`)
    } finally {
      setBusy(false)
    }
  }

  function stop() {
    if (current) void api.cancelAgent(current.id)
  }

  async function approve(approved: boolean) {
    if (current) await api.approveAgent(current.id, approved)
  }

  async function openSession(id: number) {
    const s = await api.agentSession(id)
    setCurrent(s)
    await loadFiles(s)
  }

  async function deleteSession(id: number) {
    if (!confirm('Delete this run?')) return
    await api.deleteAgent(id)
    if (current?.id === id) setCurrent(null)
    await refreshSessions()
  }

  function toggleTool(name: string, checked: boolean) {
    setToolsTouched(true)
    setSelectedTools((prev) => checked
      ? Array.from(new Set([...prev, name]))
      : prev.filter((tool) => tool !== name))
  }

  const running = busy && (current?.status === 'running' || current?.status === 'await_approval')
  const builtinTools = toolSpecs.filter((tool) => tool.source === 'builtin')
  const mcpGroups = Array.from(
    toolSpecs
      .filter((tool) => tool.source === 'mcp')
      .reduce((groups, tool) => {
        const server = tool.server || 'mcp'
        groups.set(server, [...(groups.get(server) ?? []), tool])
        return groups
      }, new Map<string, ToolSpec[]>())
      .entries(),
  )

  const dotCls = (s: string) =>
    s === 'ok' ? 'bg-emerald-400' : s === 'error' ? 'bg-red-400' : s === 'cancelled' ? 'bg-amber-400' : 'bg-primary'

  return (
    <div className="flex h-full min-w-0">
      <aside className="flex w-[240px] shrink-0 flex-col gap-3 border-r border-border bg-card p-3 max-lg:w-[72px]">
        <Button onClick={() => setCurrent(null)} className="w-full justify-start gap-2 max-lg:justify-center max-lg:px-0" title="New run">
          <Plus className="size-4" />
          <span className="max-lg:hidden">New run</span>
        </Button>
        <ScrollArea className="-mx-1 flex-1">
          <nav className="flex flex-col gap-0.5 px-1">
            {sessions.length === 0 && <p className="px-2 py-4 text-sm text-muted-foreground max-lg:hidden">No runs yet.</p>}
            {sessions.map((s) => (
              <div
                key={s.id}
                className={cn(
                  'group flex items-center justify-between gap-1 rounded-md px-2.5 py-2 text-sm transition-colors',
                  current?.id === s.id ? 'bg-accent text-foreground' : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                )}
              >
                <Tooltip>
                  <TooltipTrigger asChild>
                    <button className="flex min-w-0 flex-1 items-center gap-2 text-left outline-none max-lg:justify-center" onClick={() => void openSession(s.id)}>
                      <span className={cn('size-2 shrink-0 rounded-full', dotCls(s.status))} />
                      <span className="truncate max-lg:hidden">{s.goal || '(no goal)'}</span>
                    </button>
                  </TooltipTrigger>
                  <TooltipContent side="right" className="max-w-xs">{s.goal || '(no goal)'}</TooltipContent>
                </Tooltip>
                <button
                  aria-label="Delete run"
                  className="shrink-0 rounded p-0.5 text-muted-foreground opacity-60 transition-opacity hover:text-red-400 hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100 max-lg:hidden"
                  onClick={() => void deleteSession(s.id)}
                >
                  <X className="size-3.5" />
                </button>
              </div>
            ))}
          </nav>
        </ScrollArea>
      </aside>

      <main className="min-w-0 flex-1 overflow-y-auto p-6 max-lg:p-4">
        <div className="space-y-3">
          <div>
            <h1 className="text-xl font-semibold">Agent</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Run tool-using tasks, inspect every step, and approve actions when needed.
            </p>
          </div>

          <Textarea
            className="min-h-24 resize-y"
            placeholder="Describe a task for the agent, e.g. 'Read config.py and tell me which port it uses.'"
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
          />
          <div className="flex flex-wrap items-center gap-2">
            <ModelSelector
              value={modelId || ''}
              onChange={setModelId}
              models={models}
              placeholder="Pick a model"
              className="w-[260px] max-lg:w-full"
            />
            <Select value={mode} onValueChange={(v) => setMode(v as 'auto' | 'approve')}>
              <SelectTrigger className="w-[190px] max-lg:w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="auto">Auto</SelectItem>
                <SelectItem value="approve">Approve each action</SelectItem>
              </SelectContent>
            </Select>
            <label className="inline-flex items-center gap-2 rounded-md border border-border bg-card px-3 py-2 text-sm text-muted-foreground">
              <input className="accent-[var(--accent)]" type="checkbox" checked={workspace} disabled={team} onChange={(e) => setWorkspace(e.target.checked)} />
              Build/run workspace
            </label>
            <label className="inline-flex items-center gap-2 rounded-md border border-border bg-card px-3 py-2 text-sm text-muted-foreground">
              <input className="accent-[var(--accent)]" type="checkbox" checked={team} onChange={(e) => setTeam(e.target.checked)} />
              Team (plan→code→review→test)
            </label>
            <Button variant="outline" className="gap-1.5" onClick={() => setPicking(true)}>
              <Paperclip className="size-4" />
              Attach data
            </Button>
            {running
              ? <Button variant="destructive" className="gap-1.5" onClick={stop}><Square className="size-4" /> Stop</Button>
              : <Button className="gap-1.5" disabled={busy || !goal.trim() || !modelId || selectedTools.length === 0} onClick={() => void run()}>
                  <Play className="size-4" />
                  {team ? 'Run team' : 'Run agent'}
                </Button>}
          </div>
          {dataFiles.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {dataFiles.map((f) => (
                <Badge key={f} variant="secondary" className="gap-1.5">
                  <Database className="size-3" />
                  {f.split('/').pop()}
                  <button className="rounded-sm text-muted-foreground hover:text-red-400" onClick={() => setDataFiles(dataFiles.filter((x) => x !== f))} aria-label="Remove data file">
                    <X className="size-3" />
                  </button>
                </Badge>
              ))}
            </div>
          )}
          <div className="rounded-lg border border-border bg-card p-3">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Wrench className="size-4 text-primary" />
                <h2 className="text-sm font-medium">Agent tools</h2>
                <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">
                  {selectedTools.length} selected
                </Badge>
              </div>
              {mcpGroups.length > 0 && (
                <Badge variant="outline" className="border-amber-900/60 bg-amber-500/10 text-amber-300">
                  MCP tools require approval
                </Badge>
              )}
            </div>
            <div className="grid gap-3 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
              <div className="space-y-1.5">
                <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Built-in</div>
                <div className="grid gap-1.5 sm:grid-cols-2">
                  {builtinTools.map((tool) => (
                    <label key={tool.name} className="flex min-w-0 cursor-pointer items-start gap-2 rounded-md border border-border bg-secondary/30 p-2 text-sm hover:bg-secondary/50">
                      <Checkbox checked={selectedTools.includes(tool.name)} onCheckedChange={(checked) => toggleTool(tool.name, checked === true)} />
                      <span className="min-w-0">
                        <span className="block truncate font-medium">{tool.name}</span>
                        <span className="line-clamp-2 text-xs leading-relaxed text-muted-foreground">{tool.description}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </div>
              <div className="space-y-2">
                <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">MCP</div>
                {mcpGroups.length === 0 ? (
                  <div className="rounded-md border border-dashed border-border bg-secondary/20 p-3 text-sm text-muted-foreground">
                    No MCP tools registered.
                  </div>
                ) : (
                  mcpGroups.map(([server, serverTools]) => (
                    <div key={server} className="rounded-md border border-border bg-secondary/20 p-2">
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <div className="truncate text-sm font-medium">{server}</div>
                        <Badge variant="secondary">{serverTools.length}</Badge>
                      </div>
                      <div className="grid gap-1.5 sm:grid-cols-2">
                        {serverTools.map((tool) => (
                          <label key={tool.name} className="flex min-w-0 cursor-pointer items-start gap-2 rounded-md border border-border bg-background/40 p-2 text-sm hover:bg-secondary/50">
                            <Checkbox checked={selectedTools.includes(tool.name)} onCheckedChange={(checked) => toggleTool(tool.name, checked === true)} />
                            <span className="min-w-0">
                              <span className="block truncate font-mono text-xs font-medium">{tool.name}</span>
                              <span className="line-clamp-2 text-xs leading-relaxed text-muted-foreground">{tool.description}</span>
                            </span>
                          </label>
                        ))}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
          {msg && (
            <div className="rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">
              {msg}
            </div>
          )}
        </div>

        {picking && (
          <PathPicker mode="file" title="Attach a data file"
            onPick={(p) => setDataFiles((d) => d.includes(p) ? d : [...d, p])}
            onClose={() => setPicking(false)} />
        )}

        {current && (
          <div className={cn('mt-6 rounded-xl border bg-card p-4', statusTone(current.status))}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-base font-semibold">{short(current.model_id)}</h2>
                  <Badge variant="secondary">{current.mode}</Badge>
                  <StatusBadge status={current.status} />
                  <UsageBadge usage={current.usage} />
                </div>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{current.goal}</p>
              </div>
              <div className="flex flex-wrap items-center justify-end gap-2">
                {current.started_at && (
                  <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Clock3 className="size-3.5" />
                    {new Date(current.started_at * 1000).toLocaleString()}
                  </div>
                )}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="gap-1.5"
                  onClick={() => downloadAgentMarkdown(current, files)}
                >
                  <Download className="size-3.5" />
                  Export
                </Button>
              </div>
            </div>

            <div className="mt-4 space-y-3">
              {(current.steps ?? []).map((s, i, arr) => <StepRow key={i} s={s} isLast={i === arr.length - 1} />)}
              {(current.steps ?? []).length === 0 && (
                <div className="rounded-lg border border-border bg-secondary p-3 text-sm text-muted-foreground">
                  Waiting for the first agent step…
                </div>
              )}
            </div>

            {current.status === 'await_approval' && (
              <div className="mt-4 flex flex-wrap items-center gap-2 rounded-lg border border-primary/50 bg-primary/10 p-3 text-sm">
                <span>Approve <strong>{current.steps?.[current.steps.length - 1]?.action}</strong>?</span>
                <Button size="sm" onClick={() => void approve(true)}>Approve</Button>
                <Button size="sm" variant="outline" onClick={() => void approve(false)}>Reject</Button>
              </div>
            )}
            {files.length > 0 && (
              <div className="mt-5 rounded-lg border border-border bg-background/40 p-3">
                <h3 className="mb-2 flex items-center gap-2 text-sm font-medium">
                  <FolderOpen className="size-4 text-primary" />
                  Workspace files
                </h3>
                <ul className="divide-y divide-border overflow-hidden rounded-md border border-border">
                  {files.map((f) => (
                    <li key={f.path} className="flex items-center justify-between gap-3 bg-secondary/40 px-3 py-2 text-xs">
                      <span className="flex min-w-0 items-center gap-2 font-mono">
                        <FileText className="size-3.5 shrink-0 text-muted-foreground" />
                        <span className="truncate">{f.path}</span>
                      </span>
                      <span className="shrink-0 text-muted-foreground">{f.size} B</span>
                    </li>
                  ))}
                </ul>
                {files.filter((f) => isImage(f.path)).length > 0 && (
                  <div className="mt-3 flex flex-wrap gap-3">
                    {files.filter((f) => isImage(f.path)).map((f) => (
                      <img key={f.path} className="max-w-full rounded-lg border border-border bg-white sm:w-[460px]" alt={f.path}
                        src={`/api/agent/${current.id}/file?path=${encodeURIComponent(f.path)}`} />
                    ))}
                  </div>
                )}
              </div>
            )}
            {current.answer && (
              <div className="mt-5 rounded-lg border border-emerald-900/50 bg-emerald-500/10 p-3">
                <h3 className="mb-1 text-sm font-medium text-emerald-300">Answer</h3>
                <div className="text-sm leading-relaxed">{current.answer}</div>
              </div>
            )}
            {current.error && (
              <div className="mt-4 rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">
                {current.error}
              </div>
            )}
          </div>
        )}
      </main>
    </div>
  )
}
