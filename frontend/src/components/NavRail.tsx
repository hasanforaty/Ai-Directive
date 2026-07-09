import { Activity, AudioLines, BookOpen, Bot, Boxes, Brain, Columns2, MessageSquare, Search, Scale, Settings, Sparkles, Users, Workflow } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { cn } from '@/lib/utils'

export type View = 'chat' | 'council' | 'group' | 'compare' | 'research' | 'agent' | 'workflows' | 'knowledge' | 'memory' | 'models' | 'voices' | 'dev' | 'settings'

const PAGES: { id: View; label: string; hint: string; icon: LucideIcon }[] = [
  { id: 'chat', label: 'Chat', hint: 'Talk to one model', icon: MessageSquare },
  { id: 'council', label: 'Council', hint: 'Many models, one judge', icon: Scale },
  { id: 'group', label: 'Group', hint: 'AIs discuss together', icon: Users },
  { id: 'compare', label: 'Compare', hint: 'Same prompt, many models', icon: Columns2 },
  { id: 'research', label: 'Research', hint: 'AI-led topic research', icon: Search },
  { id: 'agent', label: 'Agent', hint: 'Reasons & uses tools', icon: Bot },
  { id: 'workflows', label: 'Workflows', hint: 'Chain AI + code steps', icon: Workflow },
  { id: 'knowledge', label: 'Knowledge', hint: 'Documents + retrieval', icon: BookOpen },
  { id: 'memory', label: 'Memory', hint: 'Long-lived notes', icon: Brain },
  { id: 'models', label: 'Models', hint: 'Install & manage models', icon: Boxes },
  { id: 'voices', label: 'Voices', hint: 'Text-to-speech voices', icon: AudioLines },
  { id: 'dev', label: 'Dev', hint: 'Status + smoke tests', icon: Activity },
]

interface Props {
  view: View
  onNavigate: (v: View) => void
  downloadCount?: number
}

export function NavRail({ view, onNavigate, downloadCount = 0 }: Props) {
  return (
    <aside className="flex w-[220px] shrink-0 flex-col gap-4 border-r border-border bg-card p-3 max-lg:w-[72px]">
      <div className="flex items-center gap-2 px-1.5 pt-1.5 max-lg:justify-center max-lg:px-0">
        <span className="flex size-7 items-center justify-center rounded-md bg-primary/15 text-primary">
          <Sparkles className="size-4" />
        </span>
        <span className="text-[15px] font-semibold tracking-tight max-lg:hidden">AI Directive</span>
      </div>

      <nav className="flex flex-1 flex-col gap-0.5">
        {PAGES.map((p) => {
          const active = view === p.id
          const Icon = p.icon
          return (
            <button
              key={p.id}
              onClick={() => onNavigate(p.id)}
              aria-label={p.label}
              aria-current={active ? 'page' : undefined}
              title={p.label}
              className={cn(
                'group relative flex items-center gap-3 rounded-md px-2.5 py-2 text-left max-lg:justify-center max-lg:gap-0 max-lg:px-0',
                'outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring',
                active ? 'bg-accent text-foreground' : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
              )}
            >
              <span
                className={cn(
                  'absolute left-0 top-1.5 bottom-1.5 w-0.5 rounded-full bg-primary transition-opacity',
                  active ? 'opacity-100' : 'opacity-0',
                )}
              />
              <Icon className={cn('size-[18px] shrink-0', active ? 'text-primary' : 'text-muted-foreground group-hover:text-foreground')} />
              <span className="flex flex-col max-lg:hidden">
                <span className="flex items-center gap-2 text-sm font-medium leading-tight">
                  {p.label}
                  {p.id === 'models' && downloadCount > 0 && (
                    <span
                      className="inline-flex min-w-4 items-center justify-center rounded-full bg-primary px-1.5 text-[10px] font-semibold text-primary-foreground"
                      title={`${downloadCount} downloading`}
                    >
                      {downloadCount}
                    </span>
                  )}
                </span>
                <span className="text-[11px] leading-tight text-muted-foreground">{p.hint}</span>
              </span>
            </button>
          )
        })}
      </nav>

      <button
        onClick={() => onNavigate('settings')}
        aria-label="Settings"
        aria-current={view === 'settings' ? 'page' : undefined}
        title="Settings"
        className={cn(
          'flex items-center justify-center gap-2 rounded-md border border-border bg-secondary px-3 py-2',
          'text-sm text-muted-foreground outline-none transition-colors',
          'max-lg:px-0',
          'hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring',
          view === 'settings' && 'border-primary/50 bg-accent text-foreground',
        )}
      >
        <Settings className="size-4" />
        <span className="max-lg:hidden">Settings</span>
      </button>
    </aside>
  )
}
