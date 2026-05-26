import { AlertTriangle } from 'lucide-react'
import type { ToolSpec } from '../types'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import {
  Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectSeparator, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { PathField } from './PathPicker'
import { useEffect, useMemo, useState } from 'react'

const BUILTIN_WORKFLOW_TOOLS = new Set(['read_file', 'write_file', 'list_dir'])

type ToolConfig = {
  tool?: string
  params?: Record<string, unknown>
}

function defaultParams(tool: string): Record<string, unknown> {
  if (tool === 'read_file' || tool === 'write_file' || tool === 'list_dir') return { path: '' }
  return {}
}

function formatParams(params: Record<string, unknown> | undefined) {
  return JSON.stringify(params ?? {}, null, 2)
}

function serverGroups(tools: ToolSpec[]) {
  return Array.from(
    tools
      .filter((tool) => tool.source === 'mcp')
      .reduce((groups, tool) => {
        const server = tool.server || 'mcp'
        groups.set(server, [...(groups.get(server) ?? []), tool])
        return groups
      }, new Map<string, ToolSpec[]>())
      .entries(),
  )
}

function toolChoices(tools: ToolSpec[]) {
  const builtin = tools.filter((tool) => BUILTIN_WORKFLOW_TOOLS.has(tool.name))
  const mcp = tools.filter((tool) => tool.source === 'mcp')
  const fallback = Array.from(BUILTIN_WORKFLOW_TOOLS).map((name) => ({
    name,
    description: '',
    mutates: name === 'write_file',
    source: 'builtin' as const,
    server: null,
  }))
  return { builtin: builtin.length ? builtin : fallback, mcp, groups: serverGroups(mcp) }
}

export function WorkflowToolFields({
  config,
  toolSpecs,
  onChange,
}: {
  config: ToolConfig
  toolSpecs: ToolSpec[]
  onChange: (patch: Partial<ToolConfig>) => void
}) {
  const selectedTool = config.tool || 'read_file'
  const choices = useMemo(() => toolChoices(toolSpecs), [toolSpecs])
  const selectedSpec = [...choices.builtin, ...choices.mcp].find((tool) => tool.name === selectedTool)
  const isFileTool = selectedTool === 'read_file' || selectedTool === 'write_file' || selectedTool === 'list_dir'
  const [rawParams, setRawParams] = useState(formatParams(config.params))
  const [paramsError, setParamsError] = useState('')

  useEffect(() => {
    setRawParams(formatParams(config.params))
    setParamsError('')
  }, [selectedTool])

  function changeTool(tool: string) {
    onChange({ tool, params: defaultParams(tool) })
  }

  function changeParamsText(value: string) {
    setRawParams(value)
    try {
      const parsed = JSON.parse(value)
      if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
        setParamsError('Params must be a JSON object.')
        return
      }
      setParamsError('')
      onChange({ params: parsed as Record<string, unknown> })
    } catch {
      setParamsError('Params JSON is not valid yet.')
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Select value={selectedTool} onValueChange={changeTool}>
          <SelectTrigger className="h-9 min-w-[210px] max-w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent className="min-w-[260px] motion-reduce:!animate-none motion-reduce:!transform-none">
            <SelectGroup>
              <SelectLabel>Built-in</SelectLabel>
              {choices.builtin.map((tool) => <SelectItem key={tool.name} value={tool.name}>{tool.name}</SelectItem>)}
            </SelectGroup>
            {choices.groups.length > 0 && <SelectSeparator />}
            {choices.groups.map(([server, tools]) => (
              <SelectGroup key={server}>
                <SelectLabel>MCP · {server}</SelectLabel>
                {tools.map((tool) => <SelectItem key={tool.name} value={tool.name}>{tool.name}</SelectItem>)}
              </SelectGroup>
            ))}
          </SelectContent>
        </Select>
        {selectedSpec?.source === 'mcp' && (
          <Badge variant="outline" className="border-amber-900/60 bg-amber-500/10 text-amber-300">
            external MCP
          </Badge>
        )}
        {selectedSpec?.mutates && (
          <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">
            mutates
          </Badge>
        )}
      </div>

      {selectedSpec?.description && (
        <p className="text-xs leading-relaxed text-muted-foreground">{selectedSpec.description}</p>
      )}

      {isFileTool ? (
        <div className="flex flex-wrap items-center gap-2">
          <PathField
            value={String(config.params?.path || '')}
            mode={selectedTool === 'list_dir' ? 'dir' : 'file'}
            placeholder={selectedTool === 'list_dir' ? '/path/to/folder' : '/path/to/file'}
            onChange={(value) => onChange({ params: { ...config.params, path: value } })}
          />
          {selectedTool === 'list_dir' && (
            <Input
              placeholder="glob filter (optional, e.g. *.jpg)"
              value={String(config.params?.pattern || '')}
              className="h-9"
              onChange={(e) => onChange({ params: { ...config.params, pattern: e.target.value } })}
            />
          )}
        </div>
      ) : (
        <div className="space-y-1.5">
          <Textarea
            className={cn('min-h-24 font-mono text-xs', paramsError && 'border-red-900/70')}
            value={rawParams}
            onChange={(e) => changeParamsText(e.target.value)}
            placeholder='{"text":"hello"}'
          />
          {paramsError ? (
            <div className="flex items-center gap-1.5 text-xs text-red-300">
              <AlertTriangle className="size-3.5" />
              {paramsError}
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">Params are passed directly to the selected tool.</p>
          )}
        </div>
      )}
    </div>
  )
}
