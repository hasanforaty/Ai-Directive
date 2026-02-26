import { useEffect, useState } from 'react'
import { Plus, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { api } from '../api'
import type { AgentSession, AgentStep, Model } from '../types'
import { PathPicker } from './PathPicker'

function short(model: string) {
  return model.split('/').pop()?.split(':')[0] ?? model
}

const isImage = (p: string) => /\.(png|jpe?g|gif|svg)$/i.test(p)

interface SubResult { role?: string; answer?: string; steps?: { action: string; status: string }[] }

function StepRow({ s }: { s: AgentStep }) {
  const obs = s.observation as Record<string, unknown> | undefined
  const isErr = s.status === 'error'
  // A delegate step or a team member's step nests a sub-agent result
  // ({role, answer, steps}) — render it specially.
  const sub = obs && 'role' in obs && 'steps' in obs ? (obs as SubResult) : undefined
  return (
    <div className={`wf-run-step run-${s.status}`}>
      <div className="run-badge">
        <strong>{s.action}</strong>
        <span className="ag-args">{JSON.stringify(s.action_input)}</span>
      </div>
      {s.thought && <div className="ag-thought">{s.thought}</div>}
      {sub && !isErr ? (
        <div className="ag-subagent">
          <div className="ag-sub-head">→ {sub.role} sub-agent</div>
          <ul className="ag-sub-steps">
            {(sub.steps ?? []).map((ss, i) => (
              <li key={i} className={`run-${ss.status}`}>{ss.action}</li>
            ))}
          </ul>
          {sub.answer && <div className="ag-sub-answer">{sub.answer}</div>}
        </div>
      ) : (
        obs !== undefined && (
          <pre className={isErr ? 'ag-err' : ''}>{JSON.stringify(obs, null, 2).slice(0, 1200)}</pre>
        )
      )}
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
  const [sessions, setSessions] = useState<AgentSession[]>([])
  const [current, setCurrent] = useState<AgentSession | null>(null)
  const [files, setFiles] = useState<{ path: string; size: number }[]>([])
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    void api.models().then((m) => {
      const avail = m.filter((x) => x.available)
      setModels(avail)
      if (avail[0]) setModelId(avail[0].id)
    })
    void refreshSessions()
  }, [])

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

  const running = busy && (current?.status === 'running' || current?.status === 'await_approval')

  const dotCls = (s: string) =>
    s === 'ok' ? 'bg-emerald-400' : s === 'error' ? 'bg-red-400' : s === 'cancelled' ? 'bg-amber-400' : 'bg-primary'

  return (
    <div className="flex h-full min-w-0">
      <aside className="flex w-[240px] shrink-0 flex-col gap-3 border-r border-border bg-card p-3">
        <Button onClick={() => setCurrent(null)} className="w-full justify-start gap-2">
          <Plus className="size-4" />
          New run
        </Button>
        <ScrollArea className="-mx-1 flex-1">
          <nav className="flex flex-col gap-0.5 px-1">
            {sessions.length === 0 && <p className="px-2 py-4 text-sm text-muted-foreground">No runs yet.</p>}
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
                    <button className="flex min-w-0 flex-1 items-center gap-2 text-left outline-none" onClick={() => void openSession(s.id)}>
                      <span className={cn('size-2 shrink-0 rounded-full', dotCls(s.status))} />
                      <span className="truncate">{s.goal || '(no goal)'}</span>
                    </button>
                  </TooltipTrigger>
                  <TooltipContent side="right" className="max-w-xs">{s.goal || '(no goal)'}</TooltipContent>
                </Tooltip>
                <button
                  aria-label="Delete run"
                  className="shrink-0 rounded p-0.5 text-muted-foreground opacity-60 transition-opacity hover:text-red-400 hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100"
                  onClick={() => void deleteSession(s.id)}
                >
                  <X className="size-3.5" />
                </button>
              </div>
            ))}
          </nav>
        </ScrollArea>
      </aside>

      <main className="ag-main flex-1">
        <div className="ag-compose">
          <textarea
            className="ag-goal"
            placeholder="Describe a task for the agent, e.g. 'Read config.py and tell me which port it uses.'"
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
          />
          <div className="ag-controls">
            <select value={modelId} onChange={(e) => setModelId(e.target.value)}>
              {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
            </select>
            <select value={mode} onChange={(e) => setMode(e.target.value as 'auto' | 'approve')}>
              <option value="auto">Auto</option>
              <option value="approve">Approve each action</option>
            </select>
            <label className="ag-ws-toggle">
              <input type="checkbox" checked={workspace} disabled={team} onChange={(e) => setWorkspace(e.target.checked)} />
              Build/run workspace
            </label>
            <label className="ag-ws-toggle">
              <input type="checkbox" checked={team} onChange={(e) => setTeam(e.target.checked)} />
              Team (plan→code→review→test)
            </label>
            <button className="ag-attach" onClick={() => setPicking(true)}>+ Attach data</button>
            {running
              ? <button className="primary" onClick={stop}>Stop</button>
              : <button className="primary" disabled={busy || !goal.trim() || !modelId} onClick={() => void run()}>
                  {team ? 'Run team' : 'Run agent'}
                </button>}
          </div>
          {dataFiles.length > 0 && (
            <div className="ag-datafiles">
              {dataFiles.map((f) => (
                <span key={f} className="ag-chip">
                  {f.split('/').pop()}
                  <button onClick={() => setDataFiles(dataFiles.filter((x) => x !== f))} aria-label="remove">×</button>
                </span>
              ))}
            </div>
          )}
          <p className="muted ag-toolnote">
            {dataFiles.length > 0
              ? 'Data analysis: the attached file(s) are copied into a sandboxed workspace; the agent uses pandas/matplotlib to analyze them.'
              : team
                ? 'Team: planner → coder → reviewer → tester, each a role agent sharing one sandboxed workspace.'
                : workspace
                  ? 'Tools: read_file, list_dir, write_file, run_command — sandboxed in a fresh workspace.'
                  : 'Tools: read_file, list_dir (read-only). The agent can also delegate to a role.'}
          </p>
          {msg && <p className="wf-msg">{msg}</p>}
        </div>

        {picking && (
          <PathPicker mode="file" title="Attach a data file"
            onPick={(p) => setDataFiles((d) => d.includes(p) ? d : [...d, p])}
            onClose={() => setPicking(false)} />
        )}

        {current && (
          <div className={`wf-run ${current.status}`}>
            <h3>
              {short(current.model_id)} · {current.mode} · <span className={`status-${current.status}`}>{current.status}</span>
            </h3>
            <div className="ag-goal-shown">{current.goal}</div>
            {(current.steps ?? []).map((s, i) => <StepRow key={i} s={s} />)}
            {current.status === 'await_approval' && (
              <div className="ag-approve">
                <span>Approve <strong>{current.steps?.[current.steps.length - 1]?.action}</strong>?</span>
                <button className="primary" onClick={() => void approve(true)}>Approve</button>
                <button className="ghost" onClick={() => void approve(false)}>Reject</button>
              </div>
            )}
            {files.length > 0 && (
              <div className="ag-files">
                <h4>Workspace files</h4>
                <ul>
                  {files.map((f) => (
                    <li key={f.path}><span className="ag-file-path">{f.path}</span><span className="ag-file-size">{f.size} B</span></li>
                  ))}
                </ul>
                {files.filter((f) => isImage(f.path)).length > 0 && (
                  <div className="ag-charts">
                    {files.filter((f) => isImage(f.path)).map((f) => (
                      <img key={f.path} className="ag-chart" alt={f.path}
                        src={`/api/agent/${current.id}/file?path=${encodeURIComponent(f.path)}`} />
                    ))}
                  </div>
                )}
              </div>
            )}
            {current.answer && (
              <div className="ag-answer">
                <h4>Answer</h4>
                <div>{current.answer}</div>
              </div>
            )}
            {current.error && <div className="ag-err-banner">{current.error}</div>}
          </div>
        )}
      </main>
    </div>
  )
}
