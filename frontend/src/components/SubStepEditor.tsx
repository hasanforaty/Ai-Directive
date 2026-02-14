import type { Model } from '../types'
import { PathField } from './PathPicker'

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
    <div className="substep">
      <select value={step.type} onChange={(e) => onChange(JSON.parse(JSON.stringify(SUB_BLANK[e.target.value])))}>
        <option value="ai">AI</option><option value="council">Council</option><option value="code">Code</option><option value="tool">Tool</option>
      </select>

      {step.type === 'ai' && (<>
        <select value={step.config.model_id || ''} onChange={(e) => setC({ model_id: e.target.value })}>
          <option value="">pick a model…</option>
          {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
        </select>
        <textarea rows={2} placeholder="instruction (runs per item)" value={step.config.instruction || ''} onChange={(e) => setC({ instruction: e.target.value })} />
        <input placeholder="attach image(s) from field (vision, optional) e.g. path" value={step.config.images_from || ''} onChange={(e) => setC({ images_from: e.target.value })} />
      </>)}
      {step.type === 'council' && (<>
        <div className="cc-members">
          {models.map((m) => {
            const on = (step.config.members || []).includes(m.id)
            return <label key={m.id} className={`cc-chip ${on ? 'on' : ''}`}>
              <input type="checkbox" checked={on} onChange={() => { const cur: string[] = step.config.members || []; setC({ members: on ? cur.filter((x) => x !== m.id) : [...cur, m.id] }) }} />
              {m.label}
            </label>
          })}
        </div>
        <select value={step.config.judge || ''} onChange={(e) => setC({ judge: e.target.value })}>
          <option value="">judge…</option>{models.map((m) => <option key={m.id} value={m.id}>judge: {m.label}</option>)}
        </select>
        <textarea rows={2} placeholder="instruction" value={step.config.instruction || ''} onChange={(e) => setC({ instruction: e.target.value })} />
        <input placeholder="attach image(s) from field (vision, optional) e.g. path" value={step.config.images_from || ''} onChange={(e) => setC({ images_from: e.target.value })} />
      </>)}
      {step.type === 'code' && <textarea rows={5} className="wf-code" value={step.config.source || ''} onChange={(e) => setC({ source: e.target.value })} />}
      {step.type === 'tool' && (
        <div className="wf-tool">
          <select value={step.config.tool || 'read_file'} onChange={(e) => setC({ tool: e.target.value })}>
            <option value="read_file">read_file</option><option value="write_file">write_file</option><option value="list_dir">list_dir</option>
          </select>
          <PathField value={step.config.params?.path || ''} mode={step.config.tool === 'list_dir' ? 'dir' : 'file'}
            placeholder={step.config.tool === 'list_dir' ? '/path/to/folder' : '/path'}
            onChange={(v) => setC({ params: { ...step.config.params, path: v } })} />
        </div>
      )}

      <details className="wf-schema">
        <summary>item output schema (optional)</summary>
        <textarea rows={3} placeholder='{"type":"object",...}' value={step.schemaText} onChange={(e) => onChange({ ...step, schemaText: e.target.value })} />
      </details>
    </div>
  )
}
