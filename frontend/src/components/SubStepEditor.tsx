import type { Model } from '../types'
import { PathField } from './PathPicker'
import { ModelChip } from './ParticipantPicker'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'

// Editor for a map step's per-item sub-step. Uses the same editing shape as a
// top-level step (type/config/schemaText); the parent converts schemaText ->
// output_schema on save.
export type SubStep = { type: string; label?: string; config: Record<string, any>; schemaText: string }

const SUB_BLANK: Record<string, SubStep> = {
  ai: { type: 'ai', config: { model_id: '', instruction: '' }, schemaText: '' },
  council: { type: 'council', config: { members: [], judge: '', instruction: '' }, schemaText: '' },
  code: { type: 'code', config: { source: 'def run(data):\n    return data' }, schemaText: '' },
  tool: { type: 'tool', config: { tool: 'read_file', params: { path: '' } }, schemaText: '' },
}

export function SubStepEditor({ step, models, onChange }: { step: SubStep; models: Model[]; onChange: (s: SubStep) => void }) {
  const setC = (p: Record<string, any>) => onChange({ ...step, config: { ...step.config, ...p } })
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border bg-secondary/40 p-3">
      <Select value={step.type} onValueChange={(v) => onChange(JSON.parse(JSON.stringify(SUB_BLANK[v])))}>
        <SelectTrigger className="h-8 w-[140px]"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value="ai">AI</SelectItem><SelectItem value="council">Council</SelectItem>
          <SelectItem value="code">Code</SelectItem><SelectItem value="tool">Tool</SelectItem>
        </SelectContent>
      </Select>

      {step.type === 'ai' && (<>
        <Select value={step.config.model_id || undefined} onValueChange={(v) => setC({ model_id: v })}>
          <SelectTrigger><SelectValue placeholder="pick a model…" /></SelectTrigger>
          <SelectContent>{models.map((m) => <SelectItem key={m.id} value={m.id}>{m.label}</SelectItem>)}</SelectContent>
        </Select>
        <Textarea rows={2} placeholder="instruction (runs per item)" value={step.config.instruction || ''} onChange={(e) => setC({ instruction: e.target.value })} />
        <Input placeholder="attach image(s) from field (vision, optional) e.g. path" value={step.config.images_from || ''} onChange={(e) => setC({ images_from: e.target.value })} />
      </>)}
      {step.type === 'council' && (<>
        <div className="flex flex-wrap gap-1.5">
          {models.map((m) => {
            const on = (step.config.members || []).includes(m.id)
            return <ModelChip key={m.id} label={m.label} on={on} onClick={() => {
              const cur: string[] = step.config.members || []
              setC({ members: on ? cur.filter((x) => x !== m.id) : [...cur, m.id] })
            }} />
          })}
        </div>
        <Select value={step.config.judge || undefined} onValueChange={(v) => setC({ judge: v })}>
          <SelectTrigger><SelectValue placeholder="judge…" /></SelectTrigger>
          <SelectContent>{models.map((m) => <SelectItem key={m.id} value={m.id}>judge: {m.label}</SelectItem>)}</SelectContent>
        </Select>
        <Textarea rows={2} placeholder="instruction" value={step.config.instruction || ''} onChange={(e) => setC({ instruction: e.target.value })} />
        <Input placeholder="attach image(s) from field (vision, optional) e.g. path" value={step.config.images_from || ''} onChange={(e) => setC({ images_from: e.target.value })} />
      </>)}
      {step.type === 'code' && (
        <Textarea rows={5} className="font-mono text-xs" value={step.config.source || ''} onChange={(e) => setC({ source: e.target.value })} />
      )}
      {step.type === 'tool' && (
        <div className="flex flex-wrap items-center gap-2">
          <Select value={step.config.tool || 'read_file'} onValueChange={(v) => setC({ tool: v })}>
            <SelectTrigger className="h-9 w-[140px]"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="read_file">read_file</SelectItem><SelectItem value="write_file">write_file</SelectItem><SelectItem value="list_dir">list_dir</SelectItem>
            </SelectContent>
          </Select>
          <PathField value={step.config.params?.path || ''} mode={step.config.tool === 'list_dir' ? 'dir' : 'file'}
            placeholder={step.config.tool === 'list_dir' ? '/path/to/folder' : '/path'}
            onChange={(v) => setC({ params: { ...step.config.params, path: v } })} />
        </div>
      )}

      <details className="text-sm text-muted-foreground">
        <summary className="cursor-pointer select-none">item output schema (optional)</summary>
        <Textarea className="mt-2 font-mono text-xs" rows={3} placeholder='{"type":"object",...}' value={step.schemaText} onChange={(e) => onChange({ ...step, schemaText: e.target.value })} />
      </details>
    </div>
  )
}
