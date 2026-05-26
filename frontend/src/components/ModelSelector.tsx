import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { Check, ChevronDown, Cloud, Cpu, Search } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { Model } from '../types'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { capabilityLabels, providerLabel, routeDecisionLabels, routeDetail, routeLabel, shortModelId } from '@/lib/modelDisplay'

type TypeFilter = 'all' | 'local' | 'cloud'
type RouteFilter = 'any' | 'free-local' | 'direct' | 'gateway' | 'tools' | 'vision' | 'high-context'
type ProviderFilter = 'all' | string

function selectableModels(models: Model[]) {
  return models.filter((m) => m.chat !== false)
}

function modelMatchesRouteFilter(model: Model, routeFilter: RouteFilter) {
  const tags = new Set(model.route_tags ?? [])
  if (routeFilter === 'any') return true
  if (routeFilter === 'free-local') return tags.has('free') || tags.has('local') || tags.has('no-api-key')
  return tags.has(routeFilter)
}

function filteredModels(models: Model[], query: string, typeFilter: TypeFilter, routeFilter: RouteFilter, providerFilter: ProviderFilter = 'all') {
  const q = query.trim().toLowerCase()
  return selectableModels(models).filter((m) => {
    if (typeFilter !== 'all' && m.type !== typeFilter) return false
    if (!modelMatchesRouteFilter(m, routeFilter)) return false
    if (providerFilter !== 'all' && m.provider !== providerFilter) return false
    if (!q) return true
    return `${m.label} ${m.id} ${m.provider} ${m.type} ${routeDetail(m)} ${(m.route_tags ?? []).join(' ')} ${m.upstream_provider ?? ''} ${m.node_name ?? ''}`.toLowerCase().includes(q)
  })
}

function providerOptions(models: Model[], query: string, typeFilter: TypeFilter, routeFilter: RouteFilter) {
  const base = filteredModels(models, query, typeFilter, routeFilter, 'all')
  const counts = base.reduce((map, model) => {
    map.set(model.provider, (map.get(model.provider) ?? 0) + 1)
    return map
  }, new Map<string, number>())
  return Array.from(counts.entries())
    .sort(([aProvider, aCount], [bProvider, bCount]) => bCount - aCount || providerLabel(aProvider).localeCompare(providerLabel(bProvider)))
}

function groupedModels(models: Model[]) {
  const byAvailability = (items: Model[]) => [...items].sort((a, b) => Number(b.available) - Number(a.available) || a.label.localeCompare(b.label))
  const local = byAvailability(models.filter((m) => m.type === 'local'))
  const cloudMap = models
    .filter((m) => m.type === 'cloud')
    .reduce((groups, model) => {
      groups.set(model.provider, [...(groups.get(model.provider) ?? []), model])
      return groups
    }, new Map<string, Model[]>())

  return {
    local,
    cloudGroups: Array.from(cloudMap.entries())
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([provider, items]) => [provider, byAvailability(items)] as [string, Model[]]),
  }
}

function FilterChip({
  active,
  children,
  onClick,
}: {
  active: boolean
  children: ReactNode
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors',
        'outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
        active ? 'border-primary bg-primary/15 text-primary' : 'border-border bg-secondary text-muted-foreground hover:bg-accent hover:text-foreground',
      )}
    >
      {children}
    </button>
  )
}

function ModelRow({
  model,
  selected,
  active,
  optionId,
  multi,
  onSelect,
  onActive,
  onKeyDown,
}: {
  model: Model
  selected: boolean
  active: boolean
  optionId: string
  multi?: boolean
  onSelect: (id: string) => void
  onActive: (id: string) => void
  onKeyDown: (e: KeyboardEvent<HTMLButtonElement>) => void
}) {
  const disabled = !model.available
  return (
    <button
      id={optionId}
      type="button"
      role="option"
      disabled={disabled}
      aria-selected={selected}
      aria-disabled={disabled}
      tabIndex={disabled ? -1 : active ? 0 : -1}
      onFocus={() => {
        if (!disabled) onActive(model.id)
      }}
      onMouseMove={() => {
        if (!disabled && !active) onActive(model.id)
      }}
      onKeyDown={onKeyDown}
      onClick={() => onSelect(model.id)}
      className={cn(
        'flex w-full items-center gap-2.5 border-b border-border px-2.5 py-2 text-left last:border-b-0',
        'outline-none transition-colors disabled:cursor-not-allowed disabled:opacity-45',
        'focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
        active ? 'bg-accent text-foreground' : selected ? 'bg-primary/10 text-foreground' : 'bg-card text-muted-foreground hover:bg-accent/60 hover:text-foreground',
      )}
    >
      {multi ? (
        <span className={cn(
          'flex size-4 shrink-0 items-center justify-center rounded border',
          selected ? 'border-primary bg-primary/20 text-primary' : 'border-border bg-secondary',
        )}>
          {selected && <Check className="size-3" />}
        </span>
      ) : (
        <span className="flex size-4 shrink-0 items-center justify-center text-primary">
          {selected && <Check className="size-4" />}
        </span>
      )}
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium leading-5">
          {model.label}{disabled ? ' — add API key' : ''}
        </span>
        <span className="block truncate text-xs text-muted-foreground">
          {routeDetail(model)}
        </span>
        <span className="mt-1 flex flex-wrap gap-1">
          <Badge variant="secondary" className="h-5 rounded-full px-1.5 text-[10px] font-medium">{routeLabel(model)}</Badge>
          {capabilityLabels(model).slice(0, 3).map((label) => (
            <Badge key={label} variant="outline" className="h-5 rounded-full px-1.5 text-[10px] font-medium">{label}</Badge>
          ))}
          {routeDecisionLabels(model).slice(0, 2).map((label) => (
            <Badge key={label} variant="outline" className="h-5 rounded-full px-1.5 text-[10px] font-medium">{label}</Badge>
          ))}
        </span>
      </span>
      {multi && selected && (
        <Badge variant="outline" className="shrink-0 border-primary/40 bg-primary/10 text-primary">selected</Badge>
      )}
    </button>
  )
}

function ModelList({
  models,
  selected,
  onSelect,
  multi = false,
  autoFocus = true,
  onCancel,
}: {
  models: Model[]
  selected: string[]
  onSelect: (id: string) => void
  multi?: boolean
  autoFocus?: boolean
  onCancel?: () => void
}) {
  const listId = useId()
  const [query, setQuery] = useState('')
  const [typeFilter, setTypeFilter] = useState<TypeFilter>('all')
  const [routeFilter, setRouteFilter] = useState<RouteFilter>('any')
  const [providerFilter, setProviderFilter] = useState<ProviderFilter>('all')
  const inputRef = useRef<HTMLInputElement>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const visible = useMemo(() => filteredModels(models, query, typeFilter, routeFilter, providerFilter), [models, query, typeFilter, routeFilter, providerFilter])
  const providers = useMemo(() => providerOptions(models, query, typeFilter, routeFilter), [models, query, typeFilter, routeFilter])
  const enabled = visible.filter((m) => m.available)
  const [activeId, setActiveId] = useState('')
  const groups = groupedModels(visible)
  const selectedOutsideFilters = useMemo(
    () => selectableModels(models).filter((m) => selected.includes(m.id) && !visible.some((v) => v.id === m.id)),
    [models, selected, visible],
  )

  useEffect(() => {
    if (autoFocus) queueMicrotask(() => inputRef.current?.focus())
  }, [autoFocus])

  useEffect(() => {
    if (!enabled.length) {
      setActiveId('')
      return
    }
    const selectedModel = enabled.find((m) => selected.includes(m.id))
    if (!enabled.some((m) => m.id === activeId)) setActiveId((selectedModel ?? enabled[0]).id)
  }, [activeId, enabled, selected])

  useEffect(() => {
    if (!activeId) return
    const row = scrollRef.current?.querySelector<HTMLElement>(`#${CSS.escape(optionId(activeId))}`)
    row?.scrollIntoView({ block: 'nearest' })
  }, [activeId])

  function moveActive(delta: number) {
    if (!enabled.length) return
    const i = Math.max(0, enabled.findIndex((m) => m.id === activeId))
    setActiveId(enabled[(i + delta + enabled.length) % enabled.length].id)
  }

  function optionId(id: string) {
    return `${listId}-${id.replace(/[^a-zA-Z0-9_-]/g, '-')}`
  }

  function selectActive() {
    if (activeId && enabled.some((m) => m.id === activeId)) onSelect(activeId)
  }

  function handleListKeys(e: KeyboardEvent<HTMLElement>) {
    const target = e.target as HTMLElement
    const targetCanSelect = target === inputRef.current || target.getAttribute('role') === 'option'

    if (e.key === 'ArrowDown') {
      e.preventDefault()
      e.stopPropagation()
      moveActive(1)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      e.stopPropagation()
      moveActive(-1)
    } else if (e.key === 'Home') {
      e.preventDefault()
      e.stopPropagation()
      if (enabled.length) setActiveId(enabled[0].id)
    } else if (e.key === 'End') {
      e.preventDefault()
      e.stopPropagation()
      if (enabled.length) setActiveId(enabled[enabled.length - 1].id)
    } else if (e.key === 'Enter' && targetCanSelect) {
      e.preventDefault()
      e.stopPropagation()
      selectActive()
    } else if (e.key === 'Escape' && onCancel) {
      e.preventDefault()
      e.stopPropagation()
      onCancel()
    }
  }

  function clearFilters() {
    setQuery('')
    setTypeFilter('all')
    setRouteFilter('any')
    setProviderFilter('all')
  }

  const renderSection = (key: string, label: string, Icon: LucideIcon, items: Model[]) => {
    if (!items.length) return null
    return (
      <section key={key} className="space-y-1">
        <div className="flex items-center gap-1.5 px-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">
          <Icon className="size-3.5" />
          {label}
        </div>
        <div className="overflow-hidden rounded-md border border-border">
          {items.map((model) => (
            <ModelRow
              key={model.id}
              model={model}
              selected={selected.includes(model.id)}
              active={activeId === model.id}
              optionId={optionId(model.id)}
              multi={multi}
              onSelect={onSelect}
              onActive={setActiveId}
              onKeyDown={handleListKeys}
            />
          ))}
        </div>
      </section>
    )
  }

  return (
    <div className="flex min-h-0 flex-col gap-2.5" onKeyDown={handleListKeys}>
      <div className="relative">
        <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          ref={inputRef}
          className="h-9 pl-9"
          placeholder="Search models..."
          role="combobox"
          aria-autocomplete="list"
          aria-controls={listId}
          aria-expanded
          aria-activedescendant={activeId ? optionId(activeId) : undefined}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      <div className="flex flex-wrap gap-1.5">
        <FilterChip active={typeFilter === 'all'} onClick={() => setTypeFilter('all')}>All</FilterChip>
        <FilterChip active={typeFilter === 'local'} onClick={() => setTypeFilter('local')}>Local</FilterChip>
        <FilterChip active={typeFilter === 'cloud'} onClick={() => setTypeFilter('cloud')}>Cloud</FilterChip>
      </div>
      <div className="flex flex-wrap gap-1.5">
        <FilterChip active={routeFilter === 'any'} onClick={() => setRouteFilter('any')}>Any route</FilterChip>
        <FilterChip active={routeFilter === 'free-local'} onClick={() => setRouteFilter('free-local')}>Free/local</FilterChip>
        <FilterChip active={routeFilter === 'direct'} onClick={() => setRouteFilter('direct')}>Direct</FilterChip>
        <FilterChip active={routeFilter === 'gateway'} onClick={() => setRouteFilter('gateway')}>Gateway</FilterChip>
        <FilterChip active={routeFilter === 'tools'} onClick={() => setRouteFilter('tools')}>Tools</FilterChip>
        <FilterChip active={routeFilter === 'vision'} onClick={() => setRouteFilter('vision')}>Vision</FilterChip>
        <FilterChip active={routeFilter === 'high-context'} onClick={() => setRouteFilter('high-context')}>High ctx</FilterChip>
      </div>
      {providers.length > 1 && (
        <div className="flex flex-wrap gap-1.5">
          <FilterChip active={providerFilter === 'all'} onClick={() => setProviderFilter('all')}>All providers</FilterChip>
          {providers.map(([provider, count]) => (
            <FilterChip key={provider} active={providerFilter === provider} onClick={() => setProviderFilter(provider)}>
              {providerLabel(provider)} <span className="opacity-70">{count}</span>
            </FilterChip>
          ))}
        </div>
      )}
      {selectedOutsideFilters.length > 0 && (
        <div className="flex items-center justify-between gap-2 rounded-md border border-amber-900/50 bg-amber-500/10 px-2.5 py-2 text-xs text-amber-200">
          <span className="min-w-0 truncate">
            Selected outside filters: {selectedOutsideFilters.map((m) => m.label).join(', ')}
          </span>
          <button type="button" className="shrink-0 font-medium text-amber-100 hover:text-white" onClick={clearFilters}>
            Clear
          </button>
        </div>
      )}
      <div ref={scrollRef} className="max-h-[min(420px,calc(100vh-180px))] overflow-y-auto overscroll-contain pr-1">
        <div className="space-y-3 p-1">
          {models.length === 0 && (
            <p className="px-1 py-4 text-sm text-muted-foreground">No models available.</p>
          )}
          {models.length > 0 && visible.length === 0 && (
            <p className="px-1 py-4 text-sm text-muted-foreground">No models match "{query}".</p>
          )}
          <div id={listId} role="listbox" aria-multiselectable={multi || undefined} aria-label="Models" className="space-y-3">
            {renderSection('local', 'Local', Cpu, groups.local)}
            {groups.cloudGroups.map(([provider, items]) =>
              renderSection(`cloud-${provider}`, `Cloud · ${providerLabel(provider)}`, Cloud, items),
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

export function ModelSelector({
  value,
  onChange,
  models,
  placeholder = 'Select a model',
  className,
}: {
  value: string
  onChange: (id: string) => void
  models: Model[]
  placeholder?: string
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const current = selectableModels(models).find((m) => m.id === value)

  function select(id: string) {
    onChange(id)
    setOpen(false)
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          role="combobox"
          aria-expanded={open}
          className={cn('h-9 min-w-0 justify-between px-3 font-normal', className)}
        >
          <span className="min-w-0 text-left">
            <span className={cn('block truncate', !current && 'text-muted-foreground')}>
              {current?.label || placeholder}
            </span>
            {current && (
              <span className="block truncate text-xs text-muted-foreground">
                {routeDetail(current)}
              </span>
            )}
          </span>
          <ChevronDown className="ml-2 size-4 shrink-0 opacity-50" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-[min(420px,calc(100vw-2rem))] p-3 motion-reduce:!animate-none motion-reduce:!transform-none">
        <ModelList models={models} selected={value ? [value] : []} onSelect={select} onCancel={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  )
}

export function ModelMultiList({
  models,
  selected,
  onToggle,
}: {
  models: Model[]
  selected: string[]
  onToggle: (id: string) => void
}) {
  return <ModelList models={models} selected={selected} onSelect={onToggle} multi />
}

export { shortModelId }
