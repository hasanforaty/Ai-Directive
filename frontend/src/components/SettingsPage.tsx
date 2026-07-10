import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Copy, FileJson, GitBranch, KeyRound, Loader2, Lock, MessageSquare, Plus, RefreshCw, ScrollText, Server, Trash2, UserRound, Wrench } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { AgentImportKind, AgentImportPreview, AgentRoleCatalogEntry, AgentRolesResponse, AgentSkillCatalogEntry, AgentSkillsResponse, EmbedChat, EmbedTranscript, GatewayConnection, GatewayEvent, GatewayTestResult, GroundingVerifierSummary, McpCatalogEntry, McpServer, Model, NodeServingInfo, RagTag, RemoteNode, RemoteNodeEvent, Settings, ToolSpec, Workflow } from '../types'
import { ModelMultiList, ModelSelector } from './ModelSelector'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'

interface Props {
  onSaved: () => void
}

const SOURCE_LABEL: Record<string, string> = {
  env: 'env',
  encrypted: 'encrypted',
  locked: 'locked',
  invalid: 'invalid',
  keychain: 'keychain',
  none: 'not set',
}

// Optional per-provider hint shown under the key field.
const PROVIDER_HINT: Record<string, string> = {
  ollama: 'Ollama Cloud (ollama.com) — paste your key to use hosted models, no `ollama signin` needed. Local Ollama uses the host above and needs no key.',
  openrouter: 'OpenRouter gateway models are listed under Models → Cloud. Free text models can appear by default; paid routes need activation.',
  agentrouter: 'AgentRouter gateway routes are separate from direct/OpenRouter routes for the same upstream model and stay disabled until activated.',
}

const PROVIDER_LABEL: Record<string, string> = {
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  gemini: 'Gemini',
  ollama: 'Ollama',
  openrouter: 'OpenRouter',
  agentrouter: 'AgentRouter',
}

function sourceTone(source: string) {
  if (source === 'env' || source === 'encrypted' || source === 'keychain') return 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300'
  if (source === 'locked' || source === 'invalid') return 'border-amber-900/60 bg-amber-500/10 text-amber-300'
  return 'border-border bg-secondary text-muted-foreground'
}

function mcpStatus(server: McpServer) {
  if (!server.enabled) return { label: 'disabled', tone: 'border-border bg-secondary text-muted-foreground' }
  if (server.connected) return { label: 'connected', tone: 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' }
  if (server.error) return { label: 'error', tone: 'border-red-900/60 bg-red-500/10 text-red-300' }
  return { label: 'not synced', tone: 'border-amber-900/60 bg-amber-500/10 text-amber-300' }
}

function formatBytes(value: number | null | undefined) {
  if (!value) return 'n/a'
  if (value < 1024 * 1024) return `${Math.round(value / 1024)} KB`
  return `${(value / (1024 * 1024)).toFixed(value >= 10 * 1024 * 1024 ? 0 : 1)} MB`
}

function formatLatency(value: number | null | undefined) {
  return value == null ? 'n/a' : `${value}ms`
}

function formatShortTime(value: number | null | undefined) {
  return value ? new Date(value * 1000).toLocaleTimeString() : 'n/a'
}

function groundingVerifierFromUsage(usage: Record<string, unknown> | null | undefined): GroundingVerifierSummary | null {
  const value = usage?.grounding_verifier
  return value && typeof value === 'object' ? value as GroundingVerifierSummary : null
}

function groundingTone(level: string | undefined) {
  if (level === 'direct') return 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300'
  if (level === 'partial') return 'border-amber-900/60 bg-amber-500/10 text-amber-300'
  if (level === 'not_applicable') return 'border-border bg-secondary text-muted-foreground'
  if (level === 'unsupported') return 'border-red-900/60 bg-red-500/10 text-red-300'
  return 'border-border bg-secondary text-muted-foreground'
}

function GroundingVerifierBadge({ verifier }: { verifier?: GroundingVerifierSummary | null }) {
  if (!verifier?.support_level) return null
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
      <Badge variant="outline" className={groundingTone(verifier.support_level)}>
        {verifier.support_level === 'direct' ? 'Verified from docs' : verifier.support_level === 'partial' ? 'Partially supported' : verifier.support_level === 'not_applicable' ? 'No source needed' : 'No direct source support'}
      </Badge>
      {verifier.reason && <span className="text-muted-foreground">{verifier.reason}</span>}
    </div>
  )
}

const drawerClass = 'group rounded-lg border border-border bg-secondary/15 [&_summary::-webkit-details-marker]:hidden'
const drawerSummaryClass = 'flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-sm font-medium hover:bg-secondary/40'

type SettingsSection = 'models' | 'gateway' | 'embeds' | 'remote' | 'imports' | 'roles' | 'skills' | 'mcp'
type GatewayRouteType = 'chat' | 'council' | 'group' | 'workflow'
type GatewayVerifierMode = 'off' | 'auto' | 'strict'
const GATEWAY_ALIAS_RE = /^[A-Za-z0-9_.:-]{2,128}$/

function splitCsvLines(value: string) {
  return value
    .split(/[\n,]/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function setNumberField(target: Record<string, unknown>, key: string, value: string, multiplier = 1) {
  const trimmed = value.trim()
  if (!trimmed) return
  const parsed = Number(trimmed)
  if (Number.isFinite(parsed) && parsed > 0) target[key] = Math.round(parsed * multiplier)
}

function routeSummary(routeType: GatewayRouteType) {
  if (routeType === 'chat') return 'Expose one selected model behind a private token.'
  if (routeType === 'council') return 'Expose a council route; members answer and the judge response is returned.'
  if (routeType === 'group') return 'Expose a group route; participant replies are joined unless one participant is selected as final.'
  return 'Expose a workflow; the latest user prompt becomes the configured workflow input.'
}

function gatewayAliasError(alias: string) {
  const trimmed = alias.trim()
  if (!trimmed) return ''
  if (!GATEWAY_ALIAS_RE.test(trimmed)) return 'Alias must be 2-128 chars and use only letters, numbers, _, ., :, or -. Use a public name, not the provider model id.'
  return ''
}

function gatewayAliasFromModelId(modelId: string) {
  const cleaned = modelId
    .trim()
    .replace(/^custom\//, '')
    .replace(/[^A-Za-z0-9_.:-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 128)
  if (cleaned.length >= 2) return cleaned
  return cleaned ? `model-${cleaned}` : 'model-route'
}

function gatewayVerifierMode(config: Record<string, unknown> | null | undefined): GatewayVerifierMode {
  const mode = String(config?.grounding_verifier_mode || '').toLowerCase()
  if (mode === 'auto' || mode === 'strict') return mode
  if (mode === 'off') return 'off'
  if ('strict_grounding' in (config || {})) return config?.strict_grounding ? 'strict' : 'off'
  return 'off'
}

function gatewayVerifierModel(config: Record<string, unknown> | null | undefined) {
  return String(config?.grounding_verifier_model || '')
}

export function SettingsPage({ onSaved }: Props) {
  const [activeSection, setActiveSection] = useState<SettingsSection>('models')
  const [settings, setSettings] = useState<Settings | null>(null)
  const [mcpServers, setMcpServers] = useState<McpServer[]>([])
  const [mcpTools, setMcpTools] = useState<ToolSpec[]>([])
  const [expandedMcp, setExpandedMcp] = useState<Record<string, boolean>>({})
  const [nodeServing, setNodeServing] = useState<NodeServingInfo | null>(null)
  const [nodeServingToken, setNodeServingToken] = useState('')
  const [savingNodeServing, setSavingNodeServing] = useState(false)
  const [remoteNodes, setRemoteNodes] = useState<RemoteNode[]>([])
  const [remoteEvents, setRemoteEvents] = useState<RemoteNodeEvent[]>([])
  const [remoteDraft, setRemoteDraft] = useState({ name: '', slug: '', base_url: '', token: '', timeout_seconds: '120', max_request_mb: '1' })
  const [remoteTokenDrafts, setRemoteTokenDrafts] = useState<Record<number, string>>({})
  const [remotePolicyDrafts, setRemotePolicyDrafts] = useState<Record<number, { timeout_seconds: string; max_request_mb: string }>>({})
  const [remoteLoading, setRemoteLoading] = useState(false)
  const [savingRemote, setSavingRemote] = useState<string | null>(null)
  const [gatewayConnections, setGatewayConnections] = useState<GatewayConnection[]>([])
  const [gatewayEvents, setGatewayEvents] = useState<GatewayEvent[]>([])
  const [gatewayModels, setGatewayModels] = useState<Model[]>([])
  const [gatewayWorkflows, setGatewayWorkflows] = useState<Workflow[]>([])
  const [gatewayRagTags, setGatewayRagTags] = useState<RagTag[]>([])
  const [gatewayDraft, setGatewayDraft] = useState({
    name: '',
    api_style: 'openai',
    model_alias: '',
    route_type: 'chat' as GatewayRouteType,
  })
  const [gatewayRouteForm, setGatewayRouteForm] = useState({
    model_id: '',
    judge: '',
    members: [] as string[],
    participants: [] as string[],
    response_mode: 'joined',
    final_participant: '',
    workflow_id: '',
    input_key: 'prompt',
    output_path: '',
    include_messages: false,
    allow_mutating_tools: false,
    allow_host_generated_code: false,
    budget_model: '',
    use_docs: false,
    doc_tags: '',
    use_memory: false,
    memory_scope: 'app',
    memory_project_path: '',
    memory_tags: '',
    memory_mode: 'auto',
    memory_turns: '',
    use_web: false,
    allow_images: false,
    allow_files: false,
    fetch_urls: '',
    system_instruction: '',
    grounding_verifier_mode: 'off' as GatewayVerifierMode,
    grounding_verifier_model: '',
  })
  const [gatewayLimitForm, setGatewayLimitForm] = useState({
    max_request_mb: '',
    max_prompt_tokens: '',
    max_runtime_seconds: '',
    max_calls_per_window: '',
    window_seconds: '60',
    block_paid: true,
  })
  const [gatewayTokens, setGatewayTokens] = useState<Record<number, string>>({})
  const [gatewayTests, setGatewayTests] = useState<Record<number, { prompt: string; result?: GatewayTestResult }>>({})
  const [gatewayVerifierDrafts, setGatewayVerifierDrafts] = useState<Record<number, { mode: GatewayVerifierMode; model: string }>>({})
  const [gatewayLoading, setGatewayLoading] = useState(false)
  const [savingGateway, setSavingGateway] = useState<string | null>(null)
  const [embedChats, setEmbedChats] = useState<EmbedChat[]>([])
  const [embedKeys, setEmbedKeys] = useState<Record<number, string>>({})
  const [embedTranscripts, setEmbedTranscripts] = useState<Record<number, { loading?: boolean; count?: number; rows?: EmbedTranscript[] }>>({})
  const [embedDraft, setEmbedDraft] = useState({
    name: '',
    connection_id: '',
    allowed_origins: 'http://localhost:5173',
    title: '',
    welcome: '',
    directive: '',
    button_label: 'AI',
    position: 'right',
    accent_color: '#6d5df6',
    max_messages: '20',
    max_request_kb: '64',
    max_calls_per_minute: '30',
    retain_transcripts: false,
    max_transcript_rows: '100',
    max_transcript_storage_kb: '512',
  })
  const [embedLoading, setEmbedLoading] = useState(false)
  const [savingEmbed, setSavingEmbed] = useState<string | null>(null)
  const [host, setHost] = useState('')
  const [keys, setKeys] = useState<Record<string, string>>({})
  const [providerProfileJson, setProviderProfileJson] = useState('')
  const [installingProviderProfile, setInstallingProviderProfile] = useState(false)
  const [savingHost, setSavingHost] = useState(false)
  const [savingProfile, setSavingProfile] = useState(false)
  const [savingProvider, setSavingProvider] = useState<string | null>(null)
  const [mcpLoading, setMcpLoading] = useState(false)
  const [refreshingMcp, setRefreshingMcp] = useState(false)
  const [savingMcp, setSavingMcp] = useState<string | null>(null)
  const [catalog, setCatalog] = useState<McpCatalogEntry[]>([])
  const [installing, setInstalling] = useState<string | null>(null)
  const [envDrafts, setEnvDrafts] = useState<Record<string, Record<string, string>>>({})
  const [mcpTrust, setMcpTrust] = useState<Record<string, boolean>>({})
  const [roles, setRoles] = useState<AgentRolesResponse | null>(null)
  const [roleCatalog, setRoleCatalog] = useState<AgentRoleCatalogEntry[]>([])
  const [rolesLoading, setRolesLoading] = useState(false)
  const [installingRole, setInstallingRole] = useState<string | null>(null)
  const [skills, setSkills] = useState<AgentSkillsResponse | null>(null)
  const [skillCatalog, setSkillCatalog] = useState<AgentSkillCatalogEntry[]>([])
  const [skillsLoading, setSkillsLoading] = useState(false)
  const [installingSkill, setInstallingSkill] = useState<string | null>(null)
  const [importKind, setImportKind] = useState<AgentImportKind>('role')
  const [importUrl, setImportUrl] = useState('')
  const [importPreview, setImportPreview] = useState<AgentImportPreview | null>(null)
  const [previewingImport, setPreviewingImport] = useState(false)
  const [installingImport, setInstallingImport] = useState(false)

  async function load() {
    const s = await api.settings()
    setSettings(s)
    setHost(s.ollama_host)
  }

  async function loadMcp() {
    setMcpLoading(true)
    try {
      const [servers, toolList, cat] = await Promise.all([api.mcpServers(), api.tools(), api.mcpCatalog()])
      setMcpServers(servers)
      setMcpTools(toolList)
      setCatalog(cat)
    } catch (e) {
      toast.error('Could not load MCP servers', { description: (e as Error).message })
    } finally {
      setMcpLoading(false)
    }
  }

  async function loadRemoteNodes() {
    setRemoteLoading(true)
    try {
      const [nodes, events] = await Promise.all([api.remoteNodes(), api.remoteNodeEvents()])
      setRemoteNodes(nodes)
      setRemotePolicyDrafts(Object.fromEntries(nodes.map((node) => [
        node.id,
        {
          timeout_seconds: String(node.timeout_seconds ?? 120),
          max_request_mb: String(((node.max_request_bytes ?? 1_048_576) / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')),
        },
      ])))
      setRemoteEvents(events)
    } catch (e) {
      toast.error('Could not load remote nodes', { description: (e as Error).message })
    } finally {
      setRemoteLoading(false)
    }
  }

  async function loadGateway() {
    setGatewayLoading(true)
    try {
      const [connections, events, models, workflows, tags] = await Promise.all([
        api.gatewayConnections(),
        api.gatewayEvents(),
        api.models(),
        api.workflows(),
        api.ragTags(),
      ])
      setGatewayConnections(connections)
      setGatewayVerifierDrafts(Object.fromEntries(connections.map((connection) => [
        connection.id,
        {
          mode: gatewayVerifierMode(connection.route_config),
          model: gatewayVerifierModel(connection.route_config),
        },
      ])))
      setGatewayEvents(events)
      setGatewayModels(models.filter((model) => model.chat !== false))
      setGatewayWorkflows(workflows)
      setGatewayRagTags(tags)
    } catch (e) {
      toast.error('Could not load API gateway routes', { description: (e as Error).message })
    } finally {
      setGatewayLoading(false)
    }
  }

  async function loadEmbeds() {
    setEmbedLoading(true)
    try {
      setEmbedChats(await api.embedChats())
    } catch (e) {
      toast.error('Could not load embedded chats', { description: (e as Error).message })
    } finally {
      setEmbedLoading(false)
    }
  }

  async function loadNodeServing() {
    try {
      setNodeServing(await api.nodeServing())
    } catch (e) {
      toast.error('Could not load node sharing status', { description: (e as Error).message })
    }
  }

  async function loadRoles() {
    setRolesLoading(true)
    try {
      const [installed, cat] = await Promise.all([api.agentRoles(), api.agentRoleCatalog()])
      setRoles(installed)
      setRoleCatalog(cat)
    } catch (e) {
      toast.error('Could not load agent roles', { description: (e as Error).message })
    } finally {
      setRolesLoading(false)
    }
  }

  async function loadSkills() {
    setSkillsLoading(true)
    try {
      const [installed, cat] = await Promise.all([api.agentSkills(), api.agentSkillCatalog()])
      setSkills(installed)
      setSkillCatalog(cat)
    } catch (e) {
      toast.error('Could not load agent skills', { description: (e as Error).message })
    } finally {
      setSkillsLoading(false)
    }
  }

  async function reloadSkills() {
    setSkillsLoading(true)
    try {
      const updated = await api.reloadAgentSkills()
      setSkills(updated)
      setSkillCatalog(await api.agentSkillCatalog())
      const count = updated.skills.length
      toast.success('Agent skills reloaded', { description: `${count} skill${count === 1 ? '' : 's'} available.` })
    } catch (e) {
      toast.error('Could not reload agent skills', { description: (e as Error).message })
    } finally {
      setSkillsLoading(false)
    }
  }

  async function installFromCatalog(entry: McpCatalogEntry) {
    if (!mcpTrust[entry.key]) {
      toast.error('Trust confirmation required', { description: 'MCP servers run unsandboxed on your machine.' })
      return
    }
    setInstalling(entry.key)
    try {
      const result = await api.mcpInstall(entry.key, envDrafts[entry.key], true)
      setMcpServers(result.servers)
      setCatalog(await api.mcpCatalog())
      setEnvDrafts((d) => ({ ...d, [entry.key]: {} }))
      setMcpTrust((d) => ({ ...d, [entry.key]: false }))
      toast.success(`Added ${entry.name}`, { description: 'It was added disabled. Review the command, then enable it to start the server.' })
    } catch (e) {
      toast.error(`Could not add ${entry.name}`, { description: (e as Error).message })
    } finally {
      setInstalling(null)
    }
  }

  async function installRole(entry: AgentRoleCatalogEntry) {
    setInstallingRole(entry.key)
    try {
      const installed = await api.installAgentRole(entry.key)
      setRoles(installed)
      setRoleCatalog(await api.agentRoleCatalog())
      toast.success(`Added ${entry.name}`)
    } catch (e) {
      toast.error(`Could not add ${entry.name}`, { description: (e as Error).message })
    } finally {
      setInstallingRole(null)
    }
  }

  async function installSkill(entry: AgentSkillCatalogEntry) {
    setInstallingSkill(entry.key)
    try {
      const installed = await api.installAgentSkill(entry.key)
      setSkills(installed)
      setSkillCatalog(await api.agentSkillCatalog())
      toast.success(`Added ${entry.name}`)
    } catch (e) {
      toast.error(`Could not add ${entry.name}`, { description: (e as Error).message })
    } finally {
      setInstallingSkill(null)
    }
  }

  async function previewGithubImport() {
    const url = importUrl.trim()
    if (!url) return
    setPreviewingImport(true)
    try {
      const preview = await api.previewAgentImport(importKind, url)
      setImportPreview(preview)
      toast.success(`Previewed ${preview.name}`)
    } catch (e) {
      setImportPreview(null)
      toast.error('Could not preview import', { description: (e as Error).message })
    } finally {
      setPreviewingImport(false)
    }
  }

  async function installGithubImport() {
    if (!importPreview) return
    setInstallingImport(true)
    try {
      const result = await api.installAgentImport(importPreview.kind, importPreview.id)
      if (result.roles) {
        setRoles({ roles: result.roles, errors: result.errors ?? {}, roles_dir: result.roles_dir ?? roles?.roles_dir ?? '' })
        setRoleCatalog(await api.agentRoleCatalog())
      }
      if (result.skills) {
        setSkills({ skills: result.skills, errors: result.errors ?? {}, skills_dir: result.skills_dir ?? skills?.skills_dir ?? '' })
        setSkillCatalog(await api.agentSkillCatalog())
      }
      toast.success(`Installed ${result.name}`)
      setImportPreview(null)
      setImportUrl('')
    } catch (e) {
      toast.error('Could not install import', { description: (e as Error).message })
    } finally {
      setInstallingImport(false)
    }
  }

  async function removeServer(name: string) {
    setSavingMcp(name)
    try {
      const result = await api.removeMcpServer(name)
      setMcpServers(result.servers)
      setCatalog(await api.mcpCatalog())
      toast.success(`Removed ${name}`)
    } catch (e) {
      toast.error(`Could not remove ${name}`, { description: (e as Error).message })
    } finally {
      setSavingMcp(null)
    }
  }

  useEffect(() => {
    const id = window.setTimeout(() => {
      void load()
      void loadMcp()
      void loadNodeServing()
      void loadRemoteNodes()
      void loadGateway()
      void loadEmbeds()
      void loadRoles()
      void loadSkills()
    }, 0)
    return () => window.clearTimeout(id)
  }, [])

  async function saveHost() {
    setSavingHost(true)
    try {
      const updated = await api.updateSettings(host.trim())
      setSettings(updated)
      onSaved()
      toast.success('Settings saved', {
        description: updated.ollama_reachable ? 'Ollama is reachable.' : 'Ollama is not reachable yet.',
      })
    } catch (e) {
      toast.error('Could not save Ollama host', { description: (e as Error).message })
    } finally {
      setSavingHost(false)
    }
  }

  async function saveResponseProfile(profile: Settings['response_profile']) {
    setSavingProfile(true)
    try {
      const updated = await api.updateSettings(host.trim(), profile)
      setSettings(updated)
      toast.success('Response profile saved')
    } catch (e) {
      toast.error('Could not save response profile', { description: (e as Error).message })
    } finally {
      setSavingProfile(false)
    }
  }

  async function saveProvider(provider: string) {
    const key = keys[provider]?.trim()
    if (!key) return
    setSavingProvider(provider)
    try {
      const updated = await api.updateProviderKey(provider, key)
      setSettings(updated)
      setKeys((prev) => ({ ...prev, [provider]: '' }))
      onSaved()
      toast.success(`${PROVIDER_LABEL[provider] ?? provider} key saved`)
    } catch (e) {
      toast.error(`Could not save ${PROVIDER_LABEL[provider] ?? provider} key`, { description: (e as Error).message })
    } finally {
      setSavingProvider(null)
    }
  }

  async function removeProvider(provider: string) {
    setSavingProvider(provider)
    try {
      const updated = await api.deleteProviderKey(provider)
      setSettings(updated)
      onSaved()
      toast.success(`${PROVIDER_LABEL[provider] ?? provider} encrypted key removed`)
    } catch (e) {
      toast.error(`Could not remove ${PROVIDER_LABEL[provider] ?? provider} key`, { description: (e as Error).message })
    } finally {
      setSavingProvider(null)
    }
  }

  async function installProviderProfile() {
    setInstallingProviderProfile(true)
    try {
      const profile = JSON.parse(providerProfileJson)
      const updated = await api.installProviderProfile(profile)
      setSettings(updated)
      setProviderProfileJson('')
      onSaved()
      toast.success('Provider profile installed')
    } catch (e) {
      const message = e instanceof SyntaxError ? 'JSON is not valid.' : (e as Error).message
      toast.error('Could not install provider profile', { description: message })
    } finally {
      setInstallingProviderProfile(false)
    }
  }

  async function readProviderProfileFile(file: File | null) {
    if (!file) return
    try {
      setProviderProfileJson(await file.text())
    } catch (e) {
      toast.error('Could not read provider JSON', { description: (e as Error).message })
    }
  }

  async function removeProviderProfile(provider: string) {
    if (!confirm(`Remove custom provider ${provider}? This also removes its encrypted key.`)) return
    setSavingProvider(provider)
    try {
      const updated = await api.deleteProviderProfile(provider)
      setSettings(updated)
      onSaved()
      toast.success('Custom provider removed')
    } catch (e) {
      toast.error('Could not remove provider profile', { description: (e as Error).message })
    } finally {
      setSavingProvider(null)
    }
  }

  function buildGatewayRouteConfig() {
    const config: Record<string, unknown> = {}
    if (gatewayDraft.route_type === 'chat') {
      if (!gatewayRouteForm.model_id) return { error: 'Choose the model this token should expose.' }
      config.model_id = gatewayRouteForm.model_id
    } else if (gatewayDraft.route_type === 'council') {
      if (!gatewayRouteForm.judge || gatewayRouteForm.members.length === 0) return { error: 'Choose at least one council member and one judge model.' }
      config.members = gatewayRouteForm.members
      config.judge = gatewayRouteForm.judge
    } else if (gatewayDraft.route_type === 'group') {
      if (gatewayRouteForm.participants.length === 0) return { error: 'Choose at least one group participant.' }
      config.participants = gatewayRouteForm.participants
      config.response_mode = gatewayRouteForm.response_mode
      if (gatewayRouteForm.response_mode === 'participant') {
        if (!gatewayRouteForm.final_participant) return { error: 'Choose the participant whose response should be returned.' }
        config.final_participant = gatewayRouteForm.final_participant
      }
    } else if (gatewayDraft.route_type === 'workflow') {
      if (!gatewayRouteForm.workflow_id) return { error: 'Choose the workflow this token should run.' }
      config.workflow_id = Number(gatewayRouteForm.workflow_id)
      config.input_key = gatewayRouteForm.input_key.trim() || 'prompt'
      if (gatewayRouteForm.output_path.trim()) config.output_path = gatewayRouteForm.output_path.trim()
      if (gatewayRouteForm.include_messages) config.include_messages = true
      if (gatewayRouteForm.allow_mutating_tools) config.allow_mutating_tools = true
      if (gatewayRouteForm.allow_host_generated_code) config.allow_host_generated_code = true
      if (gatewayRouteForm.budget_model) config.budget_model = gatewayRouteForm.budget_model
    }

    if (gatewayRouteForm.use_docs) {
      config.use_docs = true
      const tags = splitCsvLines(gatewayRouteForm.doc_tags)
      if (tags.length > 0) config.doc_tags = tags
      if (gatewayRouteForm.grounding_verifier_mode !== 'off') {
        if (!gatewayRouteForm.grounding_verifier_model) return { error: 'Choose a grounding verifier model or turn verification off.' }
        config.grounding_verifier_mode = gatewayRouteForm.grounding_verifier_mode
        config.grounding_verifier_model = gatewayRouteForm.grounding_verifier_model
      }
    }
    if (gatewayRouteForm.use_memory) {
      config.use_memory = true
      config.memory_scope = gatewayRouteForm.memory_scope || 'app'
      if (gatewayRouteForm.memory_project_path.trim()) config.memory_project_path = gatewayRouteForm.memory_project_path.trim()
      const memoryTags = splitCsvLines(gatewayRouteForm.memory_tags)
      if (memoryTags.length > 0) config.memory_tags = memoryTags
    }
    if (gatewayRouteForm.memory_mode !== 'auto') config.memory_mode = gatewayRouteForm.memory_mode
    setNumberField(config, 'memory_turns', gatewayRouteForm.memory_turns)
    if (gatewayRouteForm.use_web) config.use_web = true
    if (gatewayRouteForm.allow_images) config.allow_images = true
    if (gatewayRouteForm.allow_files) config.allow_files = true
    const fetchUrls = splitCsvLines(gatewayRouteForm.fetch_urls)
    if (fetchUrls.length > 0) config.fetch_urls = fetchUrls
    if (gatewayRouteForm.system_instruction.trim()) config.system_instruction = gatewayRouteForm.system_instruction.trim()
    return { config }
  }

  function buildGatewayLimits() {
    const limits: Record<string, unknown> = {}
    setNumberField(limits, 'max_request_bytes', gatewayLimitForm.max_request_mb, 1024 * 1024)
    setNumberField(limits, 'max_prompt_tokens', gatewayLimitForm.max_prompt_tokens)
    setNumberField(limits, 'max_runtime_seconds', gatewayLimitForm.max_runtime_seconds)
    setNumberField(limits, 'max_calls_per_window', gatewayLimitForm.max_calls_per_window)
    if (gatewayLimitForm.max_calls_per_window.trim()) setNumberField(limits, 'window_seconds', gatewayLimitForm.window_seconds)
    if (gatewayLimitForm.block_paid) limits.allow_paid = false
    return limits
  }

  async function createGatewayRoute() {
    const routeBuild = buildGatewayRouteConfig()
    const route_config = 'config' in routeBuild ? routeBuild.config : null
    const limits = buildGatewayLimits()
    const aliasError = gatewayAliasError(gatewayDraft.model_alias)
    if (!route_config || !gatewayDraft.name.trim() || !gatewayDraft.model_alias.trim() || aliasError) {
      if ('error' in routeBuild) toast.error(routeBuild.error)
      else if (aliasError) toast.error(aliasError)
      return
    }
    setSavingGateway('create')
    try {
      const created = await api.createGatewayConnection({
        name: gatewayDraft.name.trim(),
        api_style: gatewayDraft.api_style,
        model_alias: gatewayDraft.model_alias.trim(),
        route_type: gatewayDraft.route_type,
        route_config,
        limits,
        enabled: true,
      })
      setGatewayConnections((rows) => [...rows, created.connection])
      setGatewayVerifierDrafts((drafts) => ({
        ...drafts,
        [created.connection.id]: {
          mode: gatewayVerifierMode(created.connection.route_config),
          model: gatewayVerifierModel(created.connection.route_config),
        },
      }))
      setGatewayTokens((tokens) => ({ ...tokens, [created.connection.id]: created.token }))
      setGatewayDraft((d) => ({ ...d, name: '', model_alias: '' }))
      setGatewayRouteForm((form) => ({ ...form, grounding_verifier_mode: 'off', grounding_verifier_model: '' }))
      toast.success('Gateway route created', { description: 'Copy the token now; it is shown only once.' })
    } catch (e) {
      toast.error('Could not create gateway route', { description: (e as Error).message })
    } finally {
      setSavingGateway(null)
    }
  }

  async function toggleGatewayRoute(connection: GatewayConnection, enabled: boolean) {
    setSavingGateway(`toggle-${connection.id}`)
    try {
      const updated = await api.updateGatewayConnection(connection.id, { enabled })
      setGatewayConnections((rows) => rows.map((row) => row.id === updated.id ? updated : row))
    } catch (e) {
      toast.error('Could not update route', { description: (e as Error).message })
    } finally {
      setSavingGateway(null)
    }
  }

  async function saveGatewayVerifier(connection: GatewayConnection) {
    const draft = gatewayVerifierDrafts[connection.id] || {
      mode: gatewayVerifierMode(connection.route_config),
      model: gatewayVerifierModel(connection.route_config),
    }
    if (draft.mode !== 'off' && !draft.model) {
      toast.error('Choose a verifier model or turn verification off.')
      return
    }
    const route_config = { ...(connection.route_config || {}) }
    delete route_config.strict_grounding
    if (draft.mode === 'off') {
      delete route_config.grounding_verifier_mode
      delete route_config.grounding_verifier_model
    } else {
      route_config.grounding_verifier_mode = draft.mode
      route_config.grounding_verifier_model = draft.model
    }
    setSavingGateway(`verifier-${connection.id}`)
    try {
      const updated = await api.updateGatewayConnection(connection.id, { route_config })
      setGatewayConnections((rows) => rows.map((row) => row.id === updated.id ? updated : row))
      setGatewayVerifierDrafts((drafts) => ({
        ...drafts,
        [updated.id]: {
          mode: gatewayVerifierMode(updated.route_config),
          model: gatewayVerifierModel(updated.route_config),
        },
      }))
      toast.success('Verifier settings saved')
    } catch (e) {
      toast.error('Could not update verifier settings', { description: (e as Error).message })
    } finally {
      setSavingGateway(null)
    }
  }

  async function rotateGatewayToken(connection: GatewayConnection) {
    setSavingGateway(`rotate-${connection.id}`)
    try {
      const rotated = await api.rotateGatewayConnectionToken(connection.id)
      setGatewayConnections((rows) => rows.map((row) => row.id === rotated.connection.id ? rotated.connection : row))
      setGatewayTokens((tokens) => ({ ...tokens, [connection.id]: rotated.token }))
      toast.success('Token rotated', { description: 'Copy the new token now; it is shown only once.' })
    } catch (e) {
      toast.error('Could not rotate token', { description: (e as Error).message })
    } finally {
      setSavingGateway(null)
    }
  }

  async function deleteGatewayRoute(connection: GatewayConnection) {
    if (!confirm(`Delete gateway route ${connection.name}?`)) return
    setSavingGateway(`delete-${connection.id}`)
    try {
      await api.deleteGatewayConnection(connection.id)
      setGatewayConnections((rows) => rows.filter((row) => row.id !== connection.id))
      setGatewayEvents((rows) => rows.filter((row) => row.connection_id !== connection.id))
      toast.success('Gateway route deleted')
    } catch (e) {
      toast.error('Could not delete route', { description: (e as Error).message })
    } finally {
      setSavingGateway(null)
    }
  }

  async function testGatewayRoute(connection: GatewayConnection) {
    const prompt = gatewayTests[connection.id]?.prompt?.trim()
    if (!prompt) return
    setSavingGateway(`test-${connection.id}`)
    try {
      const result = await api.testGatewayConnection(connection.id, prompt)
      setGatewayTests((tests) => ({ ...tests, [connection.id]: { prompt, result } }))
      setGatewayEvents(await api.gatewayEvents())
      toast.success('Gateway route test completed')
    } catch (e) {
      toast.error('Gateway route test failed', { description: (e as Error).message })
      setGatewayEvents(await api.gatewayEvents())
    } finally {
      setSavingGateway(null)
    }
  }

  function embedBaseUrl() {
    if (window.location.port === '5173') return 'http://localhost:8000'
    return window.location.origin
  }

  function htmlAttr(value: string) {
    return value.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
  }

  function embedSnippet(chat: EmbedChat | null, key?: string) {
    const publicKey = key || '<embed-key>'
    const title = String(chat?.widget_config?.title || chat?.name || embedDraft.title || 'AI Assistant')
    const welcome = String(chat?.widget_config?.welcome || embedDraft.welcome || '')
    const buttonLabel = String(chat?.widget_config?.button_label || embedDraft.button_label || 'AI')
    const position = String(chat?.widget_config?.position || embedDraft.position || 'right')
    const accentColor = String(chat?.widget_config?.accent_color || embedDraft.accent_color || '#6d5df6')
    const welcomeAttr = welcome ? ` data-welcome="${htmlAttr(welcome)}"` : ''
    return `<script src="${embedBaseUrl()}/embed/widget.js" data-aidir-key="${htmlAttr(publicKey)}" data-title="${htmlAttr(title)}"${welcomeAttr} data-button-label="${htmlAttr(buttonLabel)}" data-position="${htmlAttr(position)}" data-accent-color="${htmlAttr(accentColor)}" async></script>`
  }

  function buildEmbedLimits() {
    const limits: Record<string, unknown> = {}
    setNumberField(limits, 'max_messages', embedDraft.max_messages)
    setNumberField(limits, 'max_request_bytes', embedDraft.max_request_kb, 1024)
    setNumberField(limits, 'max_calls_per_minute', embedDraft.max_calls_per_minute)
    if (embedDraft.retain_transcripts) {
      limits.retain_transcripts = true
      setNumberField(limits, 'max_transcript_rows', embedDraft.max_transcript_rows)
      setNumberField(limits, 'max_transcript_storage_kb', embedDraft.max_transcript_storage_kb)
    }
    return limits
  }

  async function createEmbedChat() {
    const connection_id = Number(embedDraft.connection_id)
    if (!embedDraft.name.trim() || !connection_id) return
    setSavingEmbed('create')
    try {
      const created = await api.createEmbedChat({
        name: embedDraft.name.trim(),
        connection_id,
        allowed_origins: splitCsvLines(embedDraft.allowed_origins),
        widget_config: {
          title: embedDraft.title.trim() || embedDraft.name.trim(),
          welcome: embedDraft.welcome.trim() || undefined,
          directive: embedDraft.directive.trim() || undefined,
          button_label: embedDraft.button_label.trim() || undefined,
          position: embedDraft.position,
          accent_color: embedDraft.accent_color,
        },
        limits: buildEmbedLimits(),
        enabled: true,
      })
      setEmbedChats((rows) => [...rows, created.chat].sort((a, b) => a.name.localeCompare(b.name)))
      setEmbedKeys((keys) => ({ ...keys, [created.chat.id]: created.key }))
      setEmbedDraft((draft) => ({ ...draft, name: '', title: '', welcome: '', directive: '', button_label: 'AI', position: 'right', accent_color: '#6d5df6' }))
      toast.success('Embedded chat created', { description: 'Copy the embed key or snippet now; the key is shown only once.' })
    } catch (e) {
      toast.error('Could not create embedded chat', { description: (e as Error).message })
    } finally {
      setSavingEmbed(null)
    }
  }

  async function toggleEmbedChat(chat: EmbedChat, enabled: boolean) {
    setSavingEmbed(`toggle-${chat.id}`)
    try {
      const updated = await api.updateEmbedChat(chat.id, { enabled })
      setEmbedChats((rows) => rows.map((row) => row.id === updated.id ? updated : row))
      toast.success(`${chat.name} ${enabled ? 'enabled' : 'disabled'}`)
    } catch (e) {
      toast.error('Could not update embedded chat', { description: (e as Error).message })
    } finally {
      setSavingEmbed(null)
    }
  }

  async function rotateEmbedKey(chat: EmbedChat) {
    setSavingEmbed(`rotate-${chat.id}`)
    try {
      const rotated = await api.rotateEmbedChatKey(chat.id)
      setEmbedChats((rows) => rows.map((row) => row.id === rotated.chat.id ? rotated.chat : row))
      setEmbedKeys((keys) => ({ ...keys, [chat.id]: rotated.key }))
      toast.success('Embed key rotated', { description: 'Copy the new key or snippet now; it is shown only once.' })
    } catch (e) {
      toast.error('Could not rotate embed key', { description: (e as Error).message })
    } finally {
      setSavingEmbed(null)
    }
  }

  async function deleteEmbedChat(chat: EmbedChat) {
    if (!confirm(`Delete embedded chat ${chat.name}?`)) return
    setSavingEmbed(`delete-${chat.id}`)
    try {
      await api.deleteEmbedChat(chat.id)
      setEmbedChats((rows) => rows.filter((row) => row.id !== chat.id))
      setEmbedKeys((keys) => {
        const next = { ...keys }
        delete next[chat.id]
        return next
      })
      setEmbedTranscripts((current) => {
        const next = { ...current }
        delete next[chat.id]
        return next
      })
      toast.success('Embedded chat deleted')
    } catch (e) {
      toast.error('Could not delete embedded chat', { description: (e as Error).message })
    } finally {
      setSavingEmbed(null)
    }
  }

  async function loadEmbedTranscripts(chat: EmbedChat) {
    setEmbedTranscripts((current) => ({ ...current, [chat.id]: { ...current[chat.id], loading: true } }))
    try {
      const result = await api.embedChatTranscripts(chat.id)
      setEmbedTranscripts((current) => ({ ...current, [chat.id]: { loading: false, count: result.count, rows: result.transcripts } }))
    } catch (e) {
      toast.error('Could not load embedded chat transcripts', { description: (e as Error).message })
      setEmbedTranscripts((current) => ({ ...current, [chat.id]: { ...current[chat.id], loading: false } }))
    }
  }

  async function clearEmbedTranscripts(chat: EmbedChat) {
    if (!confirm(`Delete retained transcripts for ${chat.name}?`)) return
    setSavingEmbed(`clear-transcripts-${chat.id}`)
    try {
      const result = await api.deleteEmbedChatTranscripts(chat.id)
      setEmbedTranscripts((current) => ({ ...current, [chat.id]: { loading: false, count: 0, rows: [] } }))
      toast.success('Transcripts deleted', { description: `${result.deleted} row${result.deleted === 1 ? '' : 's'} removed.` })
    } catch (e) {
      toast.error('Could not delete transcripts', { description: (e as Error).message })
    } finally {
      setSavingEmbed(null)
    }
  }

  async function refreshMcp() {
    setRefreshingMcp(true)
    try {
      const result = await api.refreshMcp()
      setMcpServers(result.servers)
      setMcpTools(await api.tools())
      toast.success('MCP refreshed', { description: `${result.total_tools} tool${result.total_tools === 1 ? '' : 's'} registered.` })
    } catch (e) {
      toast.error('Could not refresh MCP', { description: (e as Error).message })
    } finally {
      setRefreshingMcp(false)
    }
  }

  async function toggleMcp(server: McpServer, enabled: boolean) {
    const toolsForServer = mcpToolsForServer(server.name)
    const mutatingCount = toolsForServer.filter((tool) => tool.mutates).length
    const warning = mutatingCount
      ? `${server.name} will run an MCP server process on this machine outside the agent sandbox. ${mutatingCount} registered tool${mutatingCount === 1 ? '' : 's'} can mutate state and will require approval in guarded surfaces. Enable it?`
      : `${server.name} will run an MCP server process on this machine outside the agent sandbox. Enable it?`
    if (enabled && !window.confirm(warning)) {
      return
    }
    setSavingMcp(server.name)
    try {
      const updated = await api.setMcpServer(server.name, enabled)
      setMcpServers((prev) => prev.map((s) => s.name === updated.name ? updated : s))
      setMcpTools(await api.tools())
      toast.success(`${server.name} ${enabled ? 'enabled' : 'disabled'}`)
    } catch (e) {
      toast.error(`Could not update ${server.name}`, { description: (e as Error).message })
    } finally {
      setSavingMcp(null)
    }
  }

  async function addRemoteNode() {
    const name = remoteDraft.name.trim()
    const base_url = remoteDraft.base_url.trim()
    const token = remoteDraft.token.trim()
    const slug = remoteDraft.slug.trim()
    const timeout_seconds = Number(remoteDraft.timeout_seconds || 120)
    const max_request_bytes = Math.round(Number(remoteDraft.max_request_mb || 1) * 1024 * 1024)
    if (!name || !base_url || !token) return
    setSavingRemote('new')
    try {
      const node = await api.createRemoteNode({ name, base_url, token, slug: slug || undefined, enabled: true, timeout_seconds, max_request_bytes })
      setRemoteNodes((prev) => [...prev, node].sort((a, b) => a.name.localeCompare(b.name)))
      setRemotePolicyDrafts((prev) => ({
        ...prev,
        [node.id]: {
          timeout_seconds: String(node.timeout_seconds ?? 120),
          max_request_mb: String(((node.max_request_bytes ?? 1_048_576) / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')),
        },
      }))
      setRemoteDraft({ name: '', slug: '', base_url: '', token: '', timeout_seconds: '120', max_request_mb: '1' })
      onSaved()
      toast.success(`Added ${node.name}`, { description: 'Remote models will appear after the node is reachable.' })
    } catch (e) {
      toast.error('Could not add remote node', { description: (e as Error).message })
    } finally {
      setSavingRemote(null)
    }
  }

  async function toggleRemoteNode(node: RemoteNode, enabled: boolean) {
    setSavingRemote(String(node.id))
    try {
      const updated = await api.updateRemoteNode(node.id, { enabled })
      setRemoteNodes((prev) => prev.map((n) => n.id === updated.id ? updated : n))
      onSaved()
      toast.success(`${node.name} ${enabled ? 'enabled' : 'disabled'}`)
    } catch (e) {
      toast.error(`Could not update ${node.name}`, { description: (e as Error).message })
    } finally {
      setSavingRemote(null)
    }
  }

  async function removeRemoteNode(node: RemoteNode) {
    setSavingRemote(String(node.id))
    try {
      await api.deleteRemoteNode(node.id)
      setRemoteNodes((prev) => prev.filter((n) => n.id !== node.id))
      onSaved()
      toast.success(`Removed ${node.name}`)
    } catch (e) {
      toast.error(`Could not remove ${node.name}`, { description: (e as Error).message })
    } finally {
      setSavingRemote(null)
    }
  }

  async function checkRemoteNode(node: RemoteNode) {
    setSavingRemote(`check-${node.id}`)
    try {
      const result = await api.checkRemoteNode(node.id)
      setRemoteNodes((prev) => prev.map((n) => n.id === result.node.id ? result.node : n))
      setRemoteEvents(await api.remoteNodeEvents())
      if (result.ok) {
        toast.success(`${node.name} is reachable`, { description: `${result.check?.model_count ?? 0} model${result.check?.model_count === 1 ? '' : 's'} · ${formatLatency(result.check?.latency_ms)}.` })
      } else {
        toast.error(`${node.name} check failed`, { description: result.error })
      }
      onSaved()
    } catch (e) {
      toast.error(`Could not check ${node.name}`, { description: (e as Error).message })
    } finally {
      setSavingRemote(null)
    }
  }

  async function rotateRemoteNodeToken(node: RemoteNode) {
    const token = remoteTokenDrafts[node.id]?.trim()
    if (!token) return
    setSavingRemote(`token-${node.id}`)
    try {
      const updated = await api.updateRemoteNode(node.id, { token })
      setRemoteNodes((prev) => prev.map((n) => n.id === updated.id ? updated : n))
      setRemoteTokenDrafts((prev) => ({ ...prev, [node.id]: '' }))
      onSaved()
      toast.success(`${node.name} token updated`)
    } catch (e) {
      toast.error(`Could not update ${node.name} token`, { description: (e as Error).message })
    } finally {
      setSavingRemote(null)
    }
  }

  async function updateRemoteNodePolicy(node: RemoteNode, timeoutSeconds: string, maxRequestMb: string) {
    setSavingRemote(`policy-${node.id}`)
    try {
      const updated = await api.updateRemoteNode(node.id, {
        timeout_seconds: Number(timeoutSeconds),
        max_request_bytes: Math.round(Number(maxRequestMb) * 1024 * 1024),
      })
      setRemoteNodes((prev) => prev.map((n) => n.id === updated.id ? updated : n))
      setRemotePolicyDrafts((prev) => ({
        ...prev,
        [updated.id]: {
          timeout_seconds: String(updated.timeout_seconds ?? 120),
          max_request_mb: String(((updated.max_request_bytes ?? 1_048_576) / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')),
        },
      }))
      toast.success(`${node.name} policy updated`)
    } catch (e) {
      toast.error(`Could not update ${node.name} policy`, { description: (e as Error).message })
    } finally {
      setSavingRemote(null)
    }
  }

  async function rotateNodeServingToken() {
    setSavingNodeServing(true)
    try {
      const result = await api.rotateNodeServingToken()
      setNodeServing(result.info)
      setNodeServingToken(result.token)
      toast.success('Node sharing token generated', { description: 'Copy it now; it will not be shown again.' })
    } catch (e) {
      toast.error('Could not generate node token', { description: (e as Error).message })
    } finally {
      setSavingNodeServing(false)
    }
  }

  async function disableNodeServingToken() {
    setSavingNodeServing(true)
    try {
      const info = await api.deleteNodeServingToken()
      setNodeServing(info)
      setNodeServingToken('')
      toast.success('Node sharing token removed')
    } catch (e) {
      toast.error('Could not remove node token', { description: (e as Error).message })
    } finally {
      setSavingNodeServing(false)
    }
  }

  async function copyText(label: string, value: string) {
    if (!value) return
    try {
      await navigator.clipboard.writeText(value)
      toast.success(`${label} copied`)
    } catch (e) {
      toast.error(`Could not copy ${label.toLowerCase()}`, { description: (e as Error).message })
    }
  }

  const mcpToolsForServer = (server: string) =>
    mcpTools.filter((t) => t.source === 'mcp' && t.server === server)

  if (!settings) {
    return (
      <main className="h-full min-w-0 flex-1 overflow-y-auto p-6 max-lg:p-4">
        <p className="text-sm text-muted-foreground">Loading settings…</p>
      </main>
    )
  }

  const providerEntries = Object.entries(settings.providers)
  const activeProviderCount = providerEntries.filter(([, status]) => status.present).length
  const gatewayRouteBuild = buildGatewayRouteConfig()
  const gatewayRoutePreview = 'config' in gatewayRouteBuild ? gatewayRouteBuild.config : {}
  const gatewayRouteError = 'error' in gatewayRouteBuild ? gatewayRouteBuild.error : ''
  const gatewayLimitPreview = buildGatewayLimits()
  const gatewayAliasValidation = gatewayAliasError(gatewayDraft.model_alias)
  const gatewayAliasSuggestion = gatewayRouteForm.model_id ? gatewayAliasFromModelId(gatewayRouteForm.model_id) : ''
  const gatewayCanCreate = !gatewayRouteError && !gatewayAliasValidation && gatewayDraft.name.trim() && gatewayDraft.model_alias.trim()
  const embedCanCreate = Boolean(embedDraft.name.trim() && Number(embedDraft.connection_id))
  const sections: { id: SettingsSection; label: string; hint: string; icon: typeof Server; count?: number | string }[] = [
    { id: 'models', label: 'Models & keys', hint: `${activeProviderCount}/${providerEntries.length} cloud keys`, icon: KeyRound },
    { id: 'gateway', label: 'API gateway', hint: 'External app routes', icon: Lock, count: gatewayConnections.length },
    { id: 'embeds', label: 'Embed chats', hint: 'Website widgets', icon: MessageSquare, count: embedChats.length },
    { id: 'remote', label: 'Remote nodes', hint: 'LAN/server model routes', icon: Server, count: remoteNodes.length },
    { id: 'imports', label: 'GitHub import', hint: 'Review roles and skills', icon: GitBranch },
    { id: 'roles', label: 'Agent roles', hint: 'Delegation personas', icon: UserRound, count: roles?.roles.length ?? 0 },
    { id: 'skills', label: 'Agent skills', hint: 'Instruction packs', icon: ScrollText, count: skills?.skills.length ?? 0 },
    { id: 'mcp', label: 'MCP servers', hint: 'Tool connectors', icon: Wrench, count: mcpServers.length },
  ]

  return (
    <main className="h-full min-w-0 flex-1 overflow-y-auto px-7 py-6 [scrollbar-gutter:stable] max-lg:p-4">
      <div className="mb-6">
        <h1 className="text-xl font-semibold">Settings</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Configure local model access and encrypted cloud provider keys.
        </p>
      </div>

      <div className="grid min-h-0 gap-4 xl:grid-cols-[240px_minmax(0,1fr)]">
        <aside className="h-fit rounded-xl border border-border bg-card p-2 xl:sticky xl:top-6">
          <div className="mb-2 px-2 py-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Settings</div>
          <nav className="space-y-1">
            {sections.map((section) => {
              const Icon = section.icon
              const active = activeSection === section.id
              return (
                <button
                  key={section.id}
                  type="button"
                  className={cn(
                    'flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm transition-colors',
                    active ? 'bg-primary/15 text-foreground' : 'text-muted-foreground hover:bg-secondary/60 hover:text-foreground',
                  )}
                  onClick={() => setActiveSection(section.id)}
                >
                  <Icon className={cn('size-4 shrink-0', active ? 'text-primary' : 'text-muted-foreground')} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{section.label}</span>
                    <span className="block truncate text-[11px] text-muted-foreground">{section.hint}</span>
                  </span>
                  {section.count !== undefined && <Badge variant="secondary" className="shrink-0">{section.count}</Badge>}
                </button>
              )
            })}
          </nav>
        </aside>

        <div className="min-w-0">
      <div className={cn('grid gap-4 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]', activeSection !== 'models' && 'hidden')}>
        <section className="rounded-xl border border-border bg-card p-4">
          <div className="mb-4 flex items-center gap-2">
            <Server className="size-4 text-primary" />
            <h2 className="text-base font-semibold">Ollama</h2>
            <Badge variant="outline" className={cn(
              'ml-auto',
              settings.ollama_reachable ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-red-900/60 bg-red-500/10 text-red-300',
            )}>
              {settings.ollama_reachable ? 'reachable' : 'not reachable'}
            </Badge>
          </div>
          <div className="space-y-2">
            <Label htmlFor="ollama-host">Ollama host</Label>
            <Input
              id="ollama-host"
              value={host}
              onChange={(e) => setHost(e.target.value)}
              placeholder="http://localhost:11434"
            />
            <p className="text-xs leading-relaxed text-muted-foreground">
              Use localhost for this machine, or a LAN URL for another Ollama box.
            </p>
          </div>
          <div className="mt-4 flex justify-end">
            <Button onClick={saveHost} disabled={savingHost || !host.trim()}>{savingHost ? 'Saving…' : 'Save Ollama host'}</Button>
          </div>

          <div className="mt-5 border-t border-border pt-4">
            <div className="mb-2">
              <Label>Response profile</Label>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                Concise adds a short system instruction to chat and CLI completions to reduce unnecessary tokens.
              </p>
            </div>
            <div className="grid grid-cols-2 rounded-lg border border-border bg-secondary/20 p-1">
              {(['balanced', 'concise'] as Settings['response_profile'][]).map((profile) => {
                const active = settings.response_profile === profile
                return (
                  <button
                    key={profile}
                    type="button"
                    className={cn(
                      'rounded-md px-3 py-2 text-sm font-medium capitalize transition-colors disabled:cursor-not-allowed disabled:opacity-60',
                      active ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                    )}
                    disabled={savingProfile || active || !host.trim()}
                    onClick={() => void saveResponseProfile(profile)}
                  >
                    {savingProfile && !active ? 'Saving…' : profile}
                  </button>
                )
              })}
            </div>
          </div>
        </section>

        <section className="rounded-xl border border-border bg-card p-4">
          <details className="group [&_summary::-webkit-details-marker]:hidden">
            <summary className="flex cursor-pointer list-none flex-wrap items-center gap-2">
              <ChevronRight className="size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
              <KeyRound className="size-4 text-primary" />
              <div className="min-w-0 flex-1">
                <h2 className="text-base font-semibold">Cloud API keys</h2>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {activeProviderCount} of {providerEntries.length} configured. Open to add, replace, or remove provider keys.
                </p>
              </div>
              <Badge variant="outline" className={cn(
                settings.secrets_key_configured ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-amber-900/60 bg-amber-500/10 text-amber-300',
              )}>
                <Lock className="mr-1 size-3.5" />
                {settings.secrets_key_configured ? 'encryption enabled' : 'encryption key missing'}
              </Badge>
            </summary>

            <div className="mt-4 border-t border-border pt-4">
              {!settings.secrets_key_configured && (
                <div className="mb-3 rounded-lg border border-amber-900/60 bg-amber-500/10 p-3 text-sm text-amber-200">
                  <div className="flex gap-2">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                    <p>
                      Set <code>{settings.secrets_key_env}</code> in the backend environment before saving API keys.
                      Existing encrypted keys stay locked until the same value is restored.
                    </p>
                  </div>
                </div>
              )}

              <details className="group mb-3 rounded-lg border border-border bg-secondary/20 [&_summary::-webkit-details-marker]:hidden">
                <summary className="flex cursor-pointer list-none flex-wrap items-center gap-2 px-3 py-2">
                  <ChevronRight className="size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
                  <FileJson className="size-4 text-primary" />
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-medium">Custom provider JSON</div>
                    <div className="text-xs text-muted-foreground">Install OpenAI-compatible provider profiles.</div>
                  </div>
                </summary>
                <div className="border-t border-border p-3">
                  <Textarea
                    value={providerProfileJson}
                    onChange={(e) => setProviderProfileJson(e.target.value)}
                    rows={6}
                    placeholder='{"schema_version":1,"id":"my_provider","label":"My Provider","kind":"openai_compatible","base_url":"https://api.example.com/v1","auth":{"type":"bearer"},"models":[{"id":"model-name","label":"Model Name","paid":true}]}'
                    className="font-mono text-xs"
                  />
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <Input
                      type="file"
                      accept=".json,application/json"
                      className="h-9 max-w-sm"
                      onChange={(e) => {
                        void readProviderProfileFile(e.target.files?.[0] ?? null)
                        e.currentTarget.value = ''
                      }}
                    />
                    <Button
                      size="sm"
                      className="gap-1.5"
                      disabled={installingProviderProfile || !providerProfileJson.trim()}
                      onClick={() => void installProviderProfile()}
                    >
                      {installingProviderProfile ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                      Install profile
                    </Button>
                  </div>
                </div>
              </details>

              <div className="max-h-[min(62vh,560px)] space-y-2 overflow-y-auto pr-1 [scrollbar-gutter:stable]">
                {providerEntries.map(([provider, status]) => (
                  <div key={provider} className="rounded-lg border border-border bg-secondary/30 p-2.5">
                    <div className="mb-2 flex flex-wrap items-start gap-2">
                      {status.present ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-400" /> : <Lock className="mt-0.5 size-4 shrink-0 text-muted-foreground" />}
                      <div className="min-w-[180px] flex-1">
                        <div className="font-medium leading-tight">{status.label ?? PROVIDER_LABEL[provider] ?? provider}</div>
                        <div className="text-xs text-muted-foreground">{status.env_name}</div>
                        {(status.hint ?? PROVIDER_HINT[provider]) && (
                          <div className="mt-0.5 text-[11px] leading-snug text-muted-foreground">{status.hint ?? PROVIDER_HINT[provider]}</div>
                        )}
                      </div>
                      <Badge variant="outline" className={cn('shrink-0', sourceTone(status.source))}>{SOURCE_LABEL[status.source]}</Badge>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Input
                        type="password"
                        value={keys[provider] ?? ''}
                        onChange={(e) => setKeys((prev) => ({ ...prev, [provider]: e.target.value }))}
                        placeholder={status.source === 'env' ? 'Env var wins over saved keys' : 'Paste a new API key'}
                        disabled={!settings.secrets_key_configured}
                        className="h-9 min-w-[220px] flex-1"
                      />
                      <Button
                        size="sm"
                        onClick={() => void saveProvider(provider)}
                        disabled={!settings.secrets_key_configured || savingProvider === provider || !keys[provider]?.trim()}
                      >
                        {savingProvider === provider ? 'Saving…' : 'Save key'}
                      </Button>
                      <Button
                        variant="secondary"
                        size="icon"
                        title="Remove encrypted key"
                        disabled={!status.stored || savingProvider === provider}
                        onClick={() => void removeProvider(provider)}
                        className="size-9"
                      >
                        <Trash2 className="size-4" />
                      </Button>
                      {status.custom && (
                        <Button
                          variant="destructive"
                          size="sm"
                          disabled={savingProvider === provider}
                          onClick={() => void removeProviderProfile(provider)}
                        >
                          Remove provider
                        </Button>
                      )}
                    </div>
                    {status.source === 'env' && (
                      <p className="mt-2 text-xs text-muted-foreground">
                        The environment variable is currently active. A saved encrypted key will be used only when the env var is removed.
                      </p>
                    )}
                    {status.source === 'locked' && (
                      <p className="mt-2 text-xs text-amber-300">
                        An encrypted key exists, but the backend encryption key is missing.
                      </p>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </details>
        </section>
      </div>

      <section className={cn('rounded-xl border border-border bg-card p-4', activeSection !== 'gateway' && 'hidden')}>
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <Lock className="size-4 text-primary" />
            <h2 className="text-base font-semibold">API gateway routes</h2>
            <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">
              {gatewayConnections.length} configured
            </Badge>
          </div>
          <Button variant="secondary" size="sm" className="gap-1.5" onClick={() => void loadGateway()} disabled={gatewayLoading}>
            {gatewayLoading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
            Refresh
          </Button>
        </div>

        <div className="grid gap-4 xl:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
          <div className="rounded-lg border border-border bg-secondary/15 p-4">
            <div className="mb-3 text-sm font-medium">Create route</div>
            <div className="grid gap-3">
              <div className="grid gap-2 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label>Name</Label>
                  <Input value={gatewayDraft.name} onChange={(e) => setGatewayDraft((d) => ({ ...d, name: e.target.value }))} placeholder="Project docs route" />
                </div>
                <div className="space-y-1.5">
                  <Label>Alias</Label>
                  <Input value={gatewayDraft.model_alias} onChange={(e) => setGatewayDraft((d) => ({ ...d, model_alias: e.target.value }))} placeholder="project-docs" />
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span>Public model name clients send. Slashes are not allowed.</span>
                    {gatewayAliasSuggestion && gatewayDraft.model_alias.trim() !== gatewayAliasSuggestion && (
                      <button
                        type="button"
                        className="font-medium text-primary hover:underline"
                        onClick={() => setGatewayDraft((d) => ({ ...d, model_alias: gatewayAliasSuggestion }))}
                      >
                        Use {gatewayAliasSuggestion}
                      </button>
                    )}
                  </div>
                  {gatewayAliasValidation && <div className="text-xs text-amber-300">{gatewayAliasValidation}</div>}
                </div>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label>API style</Label>
                  <select
                    className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                    value={gatewayDraft.api_style}
                    onChange={(e) => setGatewayDraft((d) => ({ ...d, api_style: e.target.value }))}
                  >
                    <option value="openai">OpenAI</option>
                    <option value="anthropic">Anthropic</option>
                    <option value="both">Both</option>
                  </select>
                </div>
                <div className="space-y-1.5">
                  <Label>Route type</Label>
                  <select
                    className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                    value={gatewayDraft.route_type}
                    onChange={(e) => setGatewayDraft((d) => ({ ...d, route_type: e.target.value as GatewayRouteType }))}
                  >
                    <option value="chat">Chat</option>
                    <option value="council">Council</option>
                    <option value="group">Group</option>
                    <option value="workflow">Workflow</option>
                  </select>
                </div>
              </div>
              <div className="rounded-lg border border-border bg-background/50 p-3">
                <div className="mb-3">
                  <div className="text-sm font-medium">Route target</div>
                  <div className="text-xs text-muted-foreground">{routeSummary(gatewayDraft.route_type)}</div>
                </div>
                {gatewayDraft.route_type === 'chat' && (
                  <div className="space-y-1.5">
                    <Label>Model</Label>
                    <ModelSelector
                      value={gatewayRouteForm.model_id}
                      onChange={(model_id) => {
                        setGatewayRouteForm((form) => ({ ...form, model_id }))
                        setGatewayDraft((draft) => draft.model_alias.trim()
                          ? draft
                          : { ...draft, model_alias: gatewayAliasFromModelId(model_id) })
                      }}
                      models={gatewayModels}
                      placeholder="Choose a model"
                      className="w-full"
                    />
                  </div>
                )}
                {gatewayDraft.route_type === 'council' && (
                  <div className="space-y-3">
                    <div className="space-y-1.5">
                      <Label>Judge model</Label>
                      <ModelSelector
                        value={gatewayRouteForm.judge}
                        onChange={(judge) => setGatewayRouteForm((form) => ({ ...form, judge }))}
                        models={gatewayModels}
                        placeholder="Choose judge"
                        className="w-full"
                      />
                    </div>
                    <details className={drawerClass}>
                      <summary className={drawerSummaryClass}>
                        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                        Council members
                        <Badge variant="secondary" className="ml-auto">{gatewayRouteForm.members.length}</Badge>
                      </summary>
                      <div className="border-t border-border p-3">
                        <ModelMultiList
                          models={gatewayModels}
                          selected={gatewayRouteForm.members}
                          onToggle={(id) => setGatewayRouteForm((form) => ({
                            ...form,
                            members: form.members.includes(id) ? form.members.filter((item) => item !== id) : [...form.members, id],
                          }))}
                        />
                      </div>
                    </details>
                  </div>
                )}
                {gatewayDraft.route_type === 'group' && (
                  <div className="space-y-3">
                    <details className={drawerClass} open>
                      <summary className={drawerSummaryClass}>
                        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                        Participants
                        <Badge variant="secondary" className="ml-auto">{gatewayRouteForm.participants.length}</Badge>
                      </summary>
                      <div className="border-t border-border p-3">
                        <ModelMultiList
                          models={gatewayModels}
                          selected={gatewayRouteForm.participants}
                          onToggle={(id) => setGatewayRouteForm((form) => ({
                            ...form,
                            participants: form.participants.includes(id) ? form.participants.filter((item) => item !== id) : [...form.participants, id],
                            final_participant: form.final_participant === id ? '' : form.final_participant,
                          }))}
                        />
                      </div>
                    </details>
                    <div className="grid gap-2 sm:grid-cols-2">
                      <div className="space-y-1.5">
                        <Label>Returned answer</Label>
                        <select
                          className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                          value={gatewayRouteForm.response_mode}
                          onChange={(e) => setGatewayRouteForm((form) => ({ ...form, response_mode: e.target.value }))}
                        >
                          <option value="joined">All participant replies</option>
                          <option value="participant">One participant only</option>
                        </select>
                      </div>
                      {gatewayRouteForm.response_mode === 'participant' && (
                        <div className="space-y-1.5">
                          <Label>Final participant</Label>
                          <select
                            className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                            value={gatewayRouteForm.final_participant}
                            onChange={(e) => setGatewayRouteForm((form) => ({ ...form, final_participant: e.target.value }))}
                          >
                            <option value="">Choose participant</option>
                            {gatewayRouteForm.participants.map((id) => (
                              <option key={id} value={id}>{gatewayModels.find((model) => model.id === id)?.label ?? id}</option>
                            ))}
                          </select>
                        </div>
                      )}
                    </div>
                  </div>
                )}
                {gatewayDraft.route_type === 'workflow' && (
                  <div className="space-y-3">
                    <div className="space-y-1.5">
                      <Label>Workflow</Label>
                      <select
                        className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                        value={gatewayRouteForm.workflow_id}
                        onChange={(e) => setGatewayRouteForm((form) => ({ ...form, workflow_id: e.target.value }))}
                      >
                        <option value="">Choose workflow</option>
                        {gatewayWorkflows.map((workflow) => (
                          <option key={workflow.id} value={workflow.id}>{workflow.name}</option>
                        ))}
                      </select>
                    </div>
                    <div className="grid gap-2 sm:grid-cols-2">
                      <div className="space-y-1.5">
                        <Label>Prompt input name</Label>
                        <Input value={gatewayRouteForm.input_key} onChange={(e) => setGatewayRouteForm((form) => ({ ...form, input_key: e.target.value }))} placeholder="prompt" />
                      </div>
                      <div className="space-y-1.5">
                        <Label>Returned output path</Label>
                        <Input value={gatewayRouteForm.output_path} onChange={(e) => setGatewayRouteForm((form) => ({ ...form, output_path: e.target.value }))} placeholder="final.text or blank for full output" />
                      </div>
                    </div>
                    <div className="space-y-1.5">
                      <Label>Budget model</Label>
                      <ModelSelector
                        value={gatewayRouteForm.budget_model}
                        onChange={(budget_model) => setGatewayRouteForm((form) => ({ ...form, budget_model }))}
                        models={gatewayModels}
                        placeholder="Optional model for context budgeting"
                        className="w-full"
                      />
                    </div>
                    <div className="grid gap-2 text-sm sm:grid-cols-3">
                      <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2">
                        <Switch checked={gatewayRouteForm.include_messages} onCheckedChange={(checked) => setGatewayRouteForm((form) => ({ ...form, include_messages: checked }))} />
                        Include full messages
                      </label>
                      <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2">
                        <Switch checked={gatewayRouteForm.allow_mutating_tools} onCheckedChange={(checked) => setGatewayRouteForm((form) => ({ ...form, allow_mutating_tools: checked }))} />
                        Allow mutating tools
                      </label>
                      <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2">
                        <Switch checked={gatewayRouteForm.allow_host_generated_code} onCheckedChange={(checked) => setGatewayRouteForm((form) => ({ ...form, allow_host_generated_code: checked }))} />
                        Allow host code
                      </label>
                    </div>
                  </div>
                )}
              </div>
              <div className="rounded-lg border border-border bg-background/50 p-3">
                <div className="mb-3 text-sm font-medium">Context added to this route</div>
                <div className="grid gap-2 sm:grid-cols-3">
                  <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2 text-sm">
                    <Switch checked={gatewayRouteForm.use_docs} onCheckedChange={(checked) => setGatewayRouteForm((form) => ({ ...form, use_docs: checked }))} />
                    Documents
                  </label>
                  <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2 text-sm">
                    <Switch checked={gatewayRouteForm.use_memory} onCheckedChange={(checked) => setGatewayRouteForm((form) => ({ ...form, use_memory: checked }))} />
                    Memory
                  </label>
                  <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2 text-sm">
                    <Switch checked={gatewayRouteForm.use_web} onCheckedChange={(checked) => setGatewayRouteForm((form) => ({ ...form, use_web: checked }))} />
                    Web search
                  </label>
                  <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2 text-sm">
                    <Switch checked={gatewayRouteForm.allow_images} onCheckedChange={(checked) => setGatewayRouteForm((form) => ({ ...form, allow_images: checked }))} />
                    Image input <span className="text-xs text-muted-foreground">(vision models)</span>
                  </label>
                  <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2 text-sm">
                    <Switch checked={gatewayRouteForm.allow_files} onCheckedChange={(checked) => setGatewayRouteForm((form) => ({ ...form, allow_files: checked }))} />
                    Document input <span className="text-xs text-muted-foreground">(pdf/docx/text)</span>
                  </label>
                </div>
                {gatewayRouteForm.use_docs && (
                  <div className="mt-3 space-y-3">
                    <div className="space-y-1.5">
                      <Label>Document tags</Label>
                      <Input
                        value={gatewayRouteForm.doc_tags}
                        onChange={(e) => setGatewayRouteForm((form) => ({ ...form, doc_tags: e.target.value }))}
                        placeholder={gatewayRagTags.length ? gatewayRagTags.slice(0, 4).map((tag) => tag.name).join(', ') : 'project-a, support'}
                      />
                    </div>
                    <div className="grid gap-2 sm:grid-cols-2">
                      <div className="space-y-1.5">
                        <Label>Answer verification</Label>
                        <select
                          className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                          value={gatewayRouteForm.grounding_verifier_mode}
                          onChange={(e) => setGatewayRouteForm((form) => ({
                            ...form,
                            grounding_verifier_mode: e.target.value as GatewayVerifierMode,
                            grounding_verifier_model: e.target.value === 'off' ? '' : form.grounding_verifier_model,
                          }))}
                        >
                          <option value="off">Off - one model call</option>
                          <option value="auto">Auto - verify factual turns</option>
                          <option value="strict">Strict - verify every document answer</option>
                        </select>
                      </div>
                      {gatewayRouteForm.grounding_verifier_mode !== 'off' && (
                        <div className="space-y-1.5">
                          <Label>Verifier model</Label>
                          <ModelSelector
                            value={gatewayRouteForm.grounding_verifier_model}
                            onChange={(grounding_verifier_model) => setGatewayRouteForm((form) => ({ ...form, grounding_verifier_model }))}
                            models={gatewayModels}
                            placeholder="Choose a small, fast model"
                            className="w-full"
                          />
                        </div>
                      )}
                    </div>
                  </div>
                )}
                {gatewayRouteForm.use_memory && (
                  <div className="mt-3 grid gap-2 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <Label>Memory scope</Label>
                      <select
                        className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                        value={gatewayRouteForm.memory_scope}
                        onChange={(e) => setGatewayRouteForm((form) => ({ ...form, memory_scope: e.target.value }))}
                      >
                        <option value="app">App memory</option>
                        <option value="project">Project memory</option>
                      </select>
                    </div>
                    <div className="space-y-1.5">
                      <Label>Memory tags</Label>
                      <Input value={gatewayRouteForm.memory_tags} onChange={(e) => setGatewayRouteForm((form) => ({ ...form, memory_tags: e.target.value }))} placeholder="customer-a, release" />
                    </div>
                    {gatewayRouteForm.memory_scope === 'project' && (
                      <div className="space-y-1.5 sm:col-span-2">
                        <Label>Project path</Label>
                        <Input value={gatewayRouteForm.memory_project_path} onChange={(e) => setGatewayRouteForm((form) => ({ ...form, memory_project_path: e.target.value }))} placeholder="/path/to/project" />
                      </div>
                    )}
                  </div>
                )}
                <div className="mt-3 grid gap-2 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label>Chat memory sent to model</Label>
                    <select
                      className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                      value={gatewayRouteForm.memory_mode}
                      onChange={(e) => setGatewayRouteForm((form) => ({ ...form, memory_mode: e.target.value }))}
                    >
                      <option value="auto">Automatic</option>
                      <option value="full">Full transcript</option>
                      <option value="last_n">Last N messages</option>
                      <option value="summary">Summary-first</option>
                    </select>
                  </div>
                  <div className="space-y-1.5">
                    <Label>Memory turns</Label>
                    <Input type="number" min="1" value={gatewayRouteForm.memory_turns} onChange={(e) => setGatewayRouteForm((form) => ({ ...form, memory_turns: e.target.value }))} placeholder="Optional" />
                  </div>
                </div>
                <div className="mt-3 space-y-1.5">
                  <Label>Fixed URLs to fetch</Label>
                  <Input value={gatewayRouteForm.fetch_urls} onChange={(e) => setGatewayRouteForm((form) => ({ ...form, fetch_urls: e.target.value }))} placeholder="https://example.com/docs, one per line or comma separated" />
                </div>
                <div className="mt-3 space-y-1.5">
                  <Label>Route directive</Label>
                  <Textarea
                    value={gatewayRouteForm.system_instruction}
                    onChange={(e) => setGatewayRouteForm((form) => ({ ...form, system_instruction: e.target.value }))}
                    placeholder="Answer only from the configured route context. If the answer is not available, say you do not know."
                    rows={3}
                  />
                </div>
              </div>
              <div className="rounded-lg border border-border bg-background/50 p-3">
                <div className="mb-3">
                  <div className="text-sm font-medium">Safety and limits</div>
                  <div className="text-xs text-muted-foreground">Optional guardrails for apps using this token. Empty fields mean no limit.</div>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label>Max request size (MB)</Label>
                    <Input type="number" min="1" value={gatewayLimitForm.max_request_mb} onChange={(e) => setGatewayLimitForm((form) => ({ ...form, max_request_mb: e.target.value }))} placeholder="Example: 1" />
                  </div>
                  <div className="space-y-1.5">
                    <Label>Max prompt tokens</Label>
                    <Input type="number" min="1" value={gatewayLimitForm.max_prompt_tokens} onChange={(e) => setGatewayLimitForm((form) => ({ ...form, max_prompt_tokens: e.target.value }))} placeholder="Example: 8000" />
                  </div>
                  <div className="space-y-1.5">
                    <Label>Max runtime seconds</Label>
                    <Input type="number" min="1" value={gatewayLimitForm.max_runtime_seconds} onChange={(e) => setGatewayLimitForm((form) => ({ ...form, max_runtime_seconds: e.target.value }))} placeholder="Example: 120" />
                  </div>
                  <div className="space-y-1.5">
                    <Label>Calls per window</Label>
                    <Input type="number" min="1" value={gatewayLimitForm.max_calls_per_window} onChange={(e) => setGatewayLimitForm((form) => ({ ...form, max_calls_per_window: e.target.value }))} placeholder="Example: 60" />
                  </div>
                  <div className="space-y-1.5">
                    <Label>Window seconds</Label>
                    <Input type="number" min="1" value={gatewayLimitForm.window_seconds} onChange={(e) => setGatewayLimitForm((form) => ({ ...form, window_seconds: e.target.value }))} placeholder="60" />
                  </div>
                  <label className="flex items-center gap-2 rounded-md border border-border bg-secondary/20 p-2 text-sm">
                    <Switch checked={gatewayLimitForm.block_paid} onCheckedChange={(checked) => setGatewayLimitForm((form) => ({ ...form, block_paid: checked }))} />
                    Block paid models
                  </label>
                </div>
              </div>
              <details className={drawerClass}>
                <summary className={drawerSummaryClass}>
                  <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                  Generated config preview
                </summary>
                <div className="grid gap-3 border-t border-border p-3 sm:grid-cols-2">
                  <div>
                    <div className="mb-1 text-xs font-medium text-muted-foreground">route_config</div>
                    <pre className="max-h-52 overflow-auto rounded-md bg-background p-2 text-xs">{JSON.stringify(gatewayRoutePreview, null, 2)}</pre>
                  </div>
                  <div>
                    <div className="mb-1 text-xs font-medium text-muted-foreground">limits</div>
                    <pre className="max-h-52 overflow-auto rounded-md bg-background p-2 text-xs">{JSON.stringify(gatewayLimitPreview, null, 2)}</pre>
                  </div>
                </div>
              </details>
              {gatewayRouteError && <div className="text-xs text-amber-300">{gatewayRouteError}</div>}
              <Button onClick={() => void createGatewayRoute()} disabled={savingGateway === 'create' || !gatewayCanCreate} className="gap-1.5">
                {savingGateway === 'create' ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
                Create route
              </Button>
            </div>
          </div>

          <div className="space-y-3">
            {gatewayConnections.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border p-4 text-sm text-muted-foreground">
                No API gateway routes yet.
              </div>
            ) : (
              gatewayConnections.map((connection) => {
                const oneTimeToken = gatewayTokens[connection.id]
                const testState = gatewayTests[connection.id] ?? { prompt: '' }
                const verifierDraft = gatewayVerifierDrafts[connection.id] || {
                  mode: gatewayVerifierMode(connection.route_config),
                  model: gatewayVerifierModel(connection.route_config),
                }
                const base = window.location.origin
                const curl = `curl ${base}/v1/chat/completions -H "Authorization: Bearer ${oneTimeToken || '<token>'}" -H "Content-Type: application/json" -d '{"model":"${connection.model_alias}","messages":[{"role":"user","content":"Hello"}]}'`
                return (
                  <details key={connection.id} className="group rounded-lg border border-border bg-secondary/15 [&_summary::-webkit-details-marker]:hidden">
                    <summary className="flex cursor-pointer list-none flex-wrap items-start gap-2 p-3 hover:bg-secondary/30">
                      <ChevronRight className="mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="font-medium">{connection.name}</h3>
                          <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">{connection.route_type}</Badge>
                          <Badge variant="outline" className={connection.enabled ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-border bg-secondary text-muted-foreground'}>
                            {connection.enabled ? 'enabled' : 'disabled'}
                          </Badge>
                        </div>
                        <div className="mt-1 text-xs text-muted-foreground">
                          Alias <code>{connection.model_alias}</code> · {connection.api_style} · token {connection.token_prefix || 'not set'}
                        </div>
                      </div>
                      <Switch
                        checked={connection.enabled}
                        disabled={savingGateway === `toggle-${connection.id}`}
                        onClick={(event) => event.stopPropagation()}
                        onCheckedChange={(checked) => void toggleGatewayRoute(connection, checked)}
                      />
                    </summary>

                    <div className="space-y-3 border-t border-border p-3">
                    {oneTimeToken && (
                      <div className="rounded-md border border-amber-900/60 bg-amber-500/10 p-2 text-xs text-amber-100">
                        <div className="mb-2 font-medium">One-time token</div>
                        <div className="flex gap-2">
                          <Input value={oneTimeToken} readOnly className="h-8 font-mono text-xs" />
                          <Button size="sm" variant="secondary" onClick={() => void copyText('Gateway token', oneTimeToken)}>Copy</Button>
                        </div>
                      </div>
                    )}

                    <details className={drawerClass}>
                      <summary className={drawerSummaryClass}>
                        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                        Route details
                      </summary>
                      <div className="space-y-3 border-t border-border p-3">
                        <div className="grid gap-3 xl:grid-cols-2">
                          <div>
                            <div className="mb-1 text-xs font-medium text-muted-foreground">Route config</div>
                            <pre className="max-h-52 overflow-auto rounded-md bg-background p-2 text-xs">{JSON.stringify(connection.route_config, null, 2)}</pre>
                          </div>
                          <div>
                            <div className="mb-1 text-xs font-medium text-muted-foreground">Limits</div>
                            <pre className="max-h-52 overflow-auto rounded-md bg-background p-2 text-xs">{JSON.stringify(connection.limits, null, 2)}</pre>
                          </div>
                        </div>
                        <div className="space-y-1.5">
                          <Label>OpenAI curl</Label>
                          <div className="flex gap-2">
                            <Input value={curl} readOnly className="h-9 font-mono text-xs" />
                            <Button size="sm" variant="secondary" onClick={() => void copyText(curl, 'curl command')}>Copy</Button>
                          </div>
                        </div>
                        {Boolean(connection.route_config?.use_docs) && (
                          <div className="rounded-md border border-border bg-background/70 p-3">
                            <div className="mb-2 text-xs font-medium text-muted-foreground">Answer verification</div>
                            <div className="grid gap-2 xl:grid-cols-[minmax(0,15rem)_minmax(0,1fr)_auto]">
                              <select
                                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                                value={verifierDraft.mode}
                                onChange={(e) => setGatewayVerifierDrafts((drafts) => ({
                                  ...drafts,
                                  [connection.id]: {
                                    mode: e.target.value as GatewayVerifierMode,
                                    model: e.target.value === 'off' ? '' : verifierDraft.model,
                                  },
                                }))}
                              >
                                <option value="off">Off - one model call</option>
                                <option value="auto">Auto - verify factual turns</option>
                                <option value="strict">Strict - verify every document answer</option>
                              </select>
                              {verifierDraft.mode !== 'off' ? (
                                <ModelSelector
                                  value={verifierDraft.model}
                                  onChange={(model) => setGatewayVerifierDrafts((drafts) => ({
                                    ...drafts,
                                    [connection.id]: { ...verifierDraft, model },
                                  }))}
                                  models={gatewayModels}
                                  placeholder="Choose a small, fast verifier model"
                                  className="w-full"
                                />
                              ) : (
                                <div className="flex min-h-10 items-center text-xs text-muted-foreground">No second model call will run.</div>
                              )}
                              <Button
                                size="sm"
                                variant="secondary"
                                disabled={savingGateway === `verifier-${connection.id}`}
                                onClick={() => void saveGatewayVerifier(connection)}
                              >
                                {savingGateway === `verifier-${connection.id}` ? 'Saving…' : 'Save'}
                              </Button>
                            </div>
                          </div>
                        )}
                        <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto]">
                          <Input
                            value={testState.prompt}
                            onChange={(e) => setGatewayTests((tests) => ({ ...tests, [connection.id]: { ...testState, prompt: e.target.value } }))}
                            placeholder="Test prompt"
                          />
                          <Button
                            variant="secondary"
                            disabled={savingGateway === `test-${connection.id}` || !testState.prompt.trim()}
                            onClick={() => void testGatewayRoute(connection)}
                          >
                            {savingGateway === `test-${connection.id}` ? 'Testing…' : 'Test route'}
                          </Button>
                        </div>
                        {testState.result && (
                          <div className="rounded-md border border-border bg-background p-2 text-sm">
                            <div className="mb-1 text-xs font-medium text-muted-foreground">Response</div>
                            <div className="whitespace-pre-wrap">{testState.result.response}</div>
                            <GroundingVerifierBadge verifier={testState.result.grounding_verifier} />
                          </div>
                        )}
                      </div>
                    </details>

                    <div className="mt-3 flex flex-wrap justify-end gap-2">
                      <Button size="sm" variant="secondary" disabled={savingGateway === `rotate-${connection.id}`} onClick={() => void rotateGatewayToken(connection)}>
                        Rotate token
                      </Button>
                      <Button size="sm" variant="destructive" disabled={savingGateway === `delete-${connection.id}`} onClick={() => void deleteGatewayRoute(connection)}>
                        Delete
                      </Button>
                    </div>
                    </div>
                  </details>
                )
              })
            )}

            <details className={drawerClass}>
              <summary className={drawerSummaryClass}>
                <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                Recent gateway calls
                <Badge variant="secondary" className="ml-auto">{gatewayEvents.length}</Badge>
              </summary>
              <div className="space-y-2 border-t border-border p-3">
                {gatewayEvents.length === 0 ? (
                  <div className="text-sm text-muted-foreground">No gateway calls recorded.</div>
                ) : gatewayEvents.slice(0, 12).map((event) => (
                  <div key={event.id} className="rounded-md border border-border bg-background p-2 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="outline" className={event.status === 'ok' ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-red-900/60 bg-red-500/10 text-red-300'}>{event.status}</Badge>
                      <span>{event.connection_name || event.model_alias || 'unknown route'}</span>
                      <span className="text-muted-foreground">{event.route_type}</span>
                      <span className="ml-auto text-muted-foreground">{formatShortTime(event.created_at)} · {formatLatency(event.latency_ms)}</span>
                    </div>
                    {event.error && <div className="mt-1 text-red-300">{event.error}</div>}
                    <GroundingVerifierBadge verifier={groundingVerifierFromUsage(event.usage)} />
                  </div>
                ))}
              </div>
            </details>
          </div>
        </div>
      </section>

      <section className={cn('rounded-xl border border-border bg-card p-4', activeSection !== 'embeds' && 'hidden')}>
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <MessageSquare className="size-4 text-primary" />
            <h2 className="text-base font-semibold">Embedded website chats</h2>
            <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">
              {embedChats.length} configured
            </Badge>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="secondary"
              size="sm"
              className="gap-1.5"
              onClick={() => window.open('/embed-test.html', '_blank', 'noopener,noreferrer')}
            >
              <MessageSquare className="size-4" />
              Test locally
            </Button>
            <Button variant="secondary" size="sm" className="gap-1.5" onClick={() => void loadEmbeds()} disabled={embedLoading}>
              {embedLoading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
              Refresh
            </Button>
          </div>
        </div>

        <div className="grid gap-4 xl:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
          <div className="rounded-lg border border-border bg-secondary/15 p-4">
            <div className="mb-3">
              <div className="text-sm font-medium">Create website widget</div>
              <div className="mt-1 text-xs text-muted-foreground">
                Bind the public widget key to one existing API gateway route. The website cannot choose a different model or route.
              </div>
            </div>
            <div className="grid gap-3">
              <div className="space-y-1.5">
                <Label>Name</Label>
                <Input value={embedDraft.name} onChange={(e) => setEmbedDraft((d) => ({ ...d, name: e.target.value }))} placeholder="Hotel website concierge" />
              </div>
              <div className="space-y-1.5">
                <Label>Route</Label>
                <select
                  className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                  value={embedDraft.connection_id}
                  onChange={(e) => setEmbedDraft((d) => ({ ...d, connection_id: e.target.value }))}
                >
                  <option value="">Choose a gateway route</option>
                  {gatewayConnections.map((connection) => (
                    <option key={connection.id} value={connection.id}>
                      {connection.name} · {connection.model_alias} · {connection.route_type}
                    </option>
                  ))}
                </select>
                {gatewayConnections.length === 0 && (
                  <p className="text-xs text-amber-300">Create an API gateway route first, then bind the widget to it.</p>
                )}
              </div>
              <div className="space-y-1.5">
                <Label>Allowed website origins</Label>
                <Textarea
                  rows={3}
                  value={embedDraft.allowed_origins}
                  onChange={(e) => setEmbedDraft((d) => ({ ...d, allowed_origins: e.target.value }))}
                  placeholder="https://customer.example.com&#10;http://localhost:5173"
                />
                <p className="text-xs text-muted-foreground">
                  One origin per line or comma. Empty allows all origins and is only useful for local experiments.
                </p>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label>Widget title</Label>
                  <Input value={embedDraft.title} onChange={(e) => setEmbedDraft((d) => ({ ...d, title: e.target.value }))} placeholder="AI Assistant" />
                </div>
                <div className="space-y-1.5">
                  <Label>Welcome text</Label>
                  <Input value={embedDraft.welcome} onChange={(e) => setEmbedDraft((d) => ({ ...d, welcome: e.target.value }))} placeholder="Hi. How can I help?" />
                </div>
              </div>
              <div className="space-y-1.5">
                <Label>Widget directive</Label>
                <Textarea
                  value={embedDraft.directive}
                  onChange={(e) => setEmbedDraft((d) => ({ ...d, directive: e.target.value }))}
                  placeholder="Keep replies brief and do not answer outside the website's configured knowledge."
                  rows={3}
                />
              </div>
              <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_9rem_7rem]">
                <div className="space-y-1.5">
                  <Label>Button label</Label>
                  <Input maxLength={16} value={embedDraft.button_label} onChange={(e) => setEmbedDraft((d) => ({ ...d, button_label: e.target.value }))} placeholder="AI" />
                </div>
                <div className="space-y-1.5">
                  <Label>Position</Label>
                  <select
                    className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                    value={embedDraft.position}
                    onChange={(e) => setEmbedDraft((d) => ({ ...d, position: e.target.value }))}
                  >
                    <option value="right">Right</option>
                    <option value="left">Left</option>
                  </select>
                </div>
                <div className="space-y-1.5">
                  <Label>Accent</Label>
                  <Input type="color" value={embedDraft.accent_color} onChange={(e) => setEmbedDraft((d) => ({ ...d, accent_color: e.target.value }))} />
                </div>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label>Max messages</Label>
                  <Input type="number" min="1" value={embedDraft.max_messages} onChange={(e) => setEmbedDraft((d) => ({ ...d, max_messages: e.target.value }))} />
                </div>
                <div className="space-y-1.5">
                  <Label>Max request size (KB)</Label>
                  <Input type="number" min="1" value={embedDraft.max_request_kb} onChange={(e) => setEmbedDraft((d) => ({ ...d, max_request_kb: e.target.value }))} />
                </div>
                <div className="space-y-1.5 sm:col-span-2">
                  <Label>Max calls per minute</Label>
                  <Input type="number" min="1" value={embedDraft.max_calls_per_minute} onChange={(e) => setEmbedDraft((d) => ({ ...d, max_calls_per_minute: e.target.value }))} />
                </div>
              </div>
              <div className="rounded-md border border-border bg-background/50 p-3">
                <label className="flex items-start gap-2 text-sm">
                  <Switch checked={embedDraft.retain_transcripts} onCheckedChange={(checked) => setEmbedDraft((d) => ({ ...d, retain_transcripts: checked }))} />
                  <span>
                    <span className="block font-medium">Retain widget transcripts</span>
                    <span className="text-xs text-muted-foreground">Stores bounded user/assistant text locally for audit. Leave off for no transcript storage.</span>
                  </span>
                </label>
                {embedDraft.retain_transcripts && (
                  <div className="mt-3 grid gap-2 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <Label>Max retained rows</Label>
                      <Input type="number" min="1" value={embedDraft.max_transcript_rows} onChange={(e) => setEmbedDraft((d) => ({ ...d, max_transcript_rows: e.target.value }))} />
                    </div>
                    <div className="space-y-1.5">
                      <Label>Max storage (KB)</Label>
                      <Input type="number" min="1" value={embedDraft.max_transcript_storage_kb} onChange={(e) => setEmbedDraft((d) => ({ ...d, max_transcript_storage_kb: e.target.value }))} />
                    </div>
                  </div>
                )}
              </div>
              <details className={drawerClass}>
                <summary className={drawerSummaryClass}>
                  <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                  Snippet preview
                </summary>
                <div className="border-t border-border p-3">
                  <pre className="max-w-full overflow-x-auto whitespace-pre-wrap break-all rounded-md bg-background p-2 text-xs">{embedSnippet(null)}</pre>
                </div>
              </details>
              <Button onClick={() => void createEmbedChat()} disabled={savingEmbed === 'create' || !embedCanCreate} className="gap-1.5">
                {savingEmbed === 'create' ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
                Create widget
              </Button>
            </div>
          </div>

          <div className="space-y-3">
            {embedChats.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border p-4 text-sm text-muted-foreground">
                No embedded chats yet.
              </div>
            ) : embedChats.map((chat) => {
              const oneTimeKey = embedKeys[chat.id]
              const snippet = embedSnippet(chat, oneTimeKey)
              const transcriptState = embedTranscripts[chat.id]
              const retentionEnabled = Boolean(chat.limits?.retain_transcripts)
              return (
                <details key={chat.id} className="group rounded-lg border border-border bg-secondary/15 [&_summary::-webkit-details-marker]:hidden">
                  <summary className="flex cursor-pointer list-none flex-wrap items-start gap-2 p-3 hover:bg-secondary/30">
                    <ChevronRight className="mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="font-medium">{chat.name}</h3>
                        <Badge variant="outline" className={chat.enabled ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-border bg-secondary text-muted-foreground'}>
                          {chat.enabled ? 'enabled' : 'disabled'}
                        </Badge>
                      </div>
                      <div className="mt-1 text-xs text-muted-foreground">
                        Route {chat.connection_name || chat.connection_id} · {chat.model_alias || 'missing alias'} · key {chat.public_key_prefix || 'not set'}
                      </div>
                    </div>
                    <Switch
                      checked={chat.enabled}
                      disabled={savingEmbed === `toggle-${chat.id}`}
                      onClick={(event) => event.stopPropagation()}
                      onCheckedChange={(checked) => void toggleEmbedChat(chat, checked)}
                    />
                  </summary>

                  <div className="space-y-3 border-t border-border p-3">
                  {oneTimeKey && (
                    <div className="rounded-md border border-amber-900/60 bg-amber-500/10 p-2 text-xs text-amber-100">
                      <div className="mb-2 font-medium">One-time embed key</div>
                      <div className="flex gap-2">
                        <Input value={oneTimeKey} readOnly className="h-8 font-mono text-xs" />
                        <Button size="sm" variant="secondary" onClick={() => void copyText('Embed key', oneTimeKey)}>Copy</Button>
                      </div>
                    </div>
                  )}

                  <div className="space-y-2">
                    <div className="flex flex-wrap gap-1.5">
                      {(chat.allowed_origins.length ? chat.allowed_origins : ['all origins']).map((origin) => (
                        <Badge key={origin} variant="secondary" className="font-mono text-[11px]">{origin}</Badge>
                      ))}
                    </div>
                    <details className={drawerClass}>
                      <summary className={drawerSummaryClass}>
                        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                        Embed snippet
                      </summary>
                      <div className="space-y-2 border-t border-border p-3">
                        <pre className="max-h-40 max-w-full overflow-auto whitespace-pre-wrap break-all rounded-md bg-background p-2 text-xs">{snippet}</pre>
                        <Button size="sm" variant="secondary" className="gap-1.5" onClick={() => void copyText('Embed snippet', snippet)}>
                          <Copy className="size-3.5" />
                          Copy snippet
                        </Button>
                      </div>
                    </details>
                    <details className={drawerClass}>
                      <summary className={drawerSummaryClass}>
                        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                        Widget config and limits
                      </summary>
                      <div className="grid gap-3 border-t border-border p-3 sm:grid-cols-2">
                        <div>
                          <div className="mb-1 text-xs font-medium text-muted-foreground">widget_config</div>
                          <pre className="max-h-44 overflow-auto rounded-md bg-background p-2 text-xs">{JSON.stringify(chat.widget_config, null, 2)}</pre>
                        </div>
                        <div>
                          <div className="mb-1 text-xs font-medium text-muted-foreground">limits</div>
                          <pre className="max-h-44 overflow-auto rounded-md bg-background p-2 text-xs">{JSON.stringify(chat.limits, null, 2)}</pre>
                        </div>
                      </div>
                    </details>
                    <details className={drawerClass}>
                      <summary className={drawerSummaryClass}>
                        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
                        Retained transcripts
                        <Badge variant="secondary" className="ml-auto">{transcriptState?.count ?? (retentionEnabled ? 'on' : 'off')}</Badge>
                      </summary>
                      <div className="space-y-3 border-t border-border p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <Button size="sm" variant="secondary" disabled={transcriptState?.loading} onClick={() => void loadEmbedTranscripts(chat)}>
                            {transcriptState?.loading ? <Loader2 className="mr-1 size-3.5 animate-spin" /> : null}
                            Load recent
                          </Button>
                          <Button size="sm" variant="secondary" disabled={savingEmbed === `clear-transcripts-${chat.id}`} onClick={() => void clearEmbedTranscripts(chat)}>
                            Clear retained
                          </Button>
                          <span className="text-xs text-muted-foreground">
                            {retentionEnabled ? 'Retention is enabled for this widget.' : 'Retention is off; future calls will not be stored.'}
                          </span>
                        </div>
                        {!transcriptState?.rows?.length ? (
                          <div className="text-xs text-muted-foreground">No retained transcripts loaded.</div>
                        ) : (
                          <div className="space-y-2">
                            {transcriptState.rows.map((row) => (
                              <div key={row.id} className="rounded-md border border-border bg-background p-2 text-xs">
                                <div className="mb-1 flex flex-wrap items-center gap-2">
                                  <Badge variant="outline" className={row.status === 'ok' ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-red-900/60 bg-red-500/10 text-red-300'}>{row.status}</Badge>
                                  <span className="text-muted-foreground">{formatShortTime(row.created_at)} · {row.origin || 'unknown origin'}</span>
                                </div>
                                {row.user_message && <div><span className="text-muted-foreground">User:</span> {row.user_message}</div>}
                                {row.assistant_response && <div className="mt-1"><span className="text-muted-foreground">Assistant:</span> {row.assistant_response}</div>}
                                {row.error && <div className="mt-1 text-red-300">{row.error}</div>}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    </details>
                  </div>

                  <div className="mt-3 flex flex-wrap justify-end gap-2">
                    <Button size="sm" variant="secondary" disabled={savingEmbed === `rotate-${chat.id}`} onClick={() => void rotateEmbedKey(chat)}>
                      Rotate key
                    </Button>
                    <Button size="sm" variant="destructive" disabled={savingEmbed === `delete-${chat.id}`} onClick={() => void deleteEmbedChat(chat)}>
                      Delete
                    </Button>
                  </div>
                  </div>
                </details>
              )
            })}
          </div>
        </div>
      </section>

      <section className={cn('rounded-xl border border-border bg-card p-4', activeSection !== 'remote' && 'hidden')}>
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <Server className="size-4 text-primary" />
            <h2 className="text-base font-semibold">Remote AI Directive nodes</h2>
            <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">
              {remoteNodes.length} configured
            </Badge>
          </div>
        </div>

        <div className="space-y-4">
            <div className="rounded-lg border border-border bg-secondary/15 p-4">
              <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-sm font-semibold">Share this computer</h3>
                    {nodeServing && (
                      <Badge variant="outline" className={cn(
                        nodeServing.configured ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-amber-900/60 bg-amber-500/10 text-amber-300',
                      )}>
                        {nodeServing.configured ? `serving via ${nodeServing.token_source}` : 'not serving'}
                      </Badge>
                    )}
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    Give another AI Directive app one reachable address plus the bearer token. Model calls run here; their chat history stays on their computer.
                  </p>
                </div>
                <Button variant="outline" size="sm" className="gap-1.5" onClick={() => void loadNodeServing()}>
                  <RefreshCw className="size-3.5" />
                  Refresh
                </Button>
              </div>

              {!nodeServing ? (
                <p className="text-sm text-muted-foreground">Loading node sharing status...</p>
              ) : (
                <div className="space-y-3">
                  {!nodeServing.secrets_key_configured && nodeServing.token_manageable && (
                    <div className="rounded-lg border border-amber-900/60 bg-amber-500/10 p-3 text-sm text-amber-200">
                      <div className="flex gap-2">
                        <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                        <p>
                          Set <code>{nodeServing.secrets_key_env}</code> before generating a Settings-managed node token.
                        </p>
                      </div>
                    </div>
                  )}

                  <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(220px,0.65fr)]">
                    <div className="rounded-lg border border-border bg-background/30 p-3">
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Address to share</span>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 gap-1.5"
                          disabled={(nodeServing.suggested_urls[0] ?? nodeServing.request_base_url).length === 0}
                          onClick={() => void copyText('Address', nodeServing.suggested_urls[0] ?? nodeServing.request_base_url)}
                        >
                          <Copy className="size-3.5" />
                          Copy
                        </Button>
                      </div>
                      <div className="truncate rounded-md border border-border bg-secondary/30 px-3 py-2 font-mono text-sm">
                        {nodeServing.suggested_urls[0] ?? nodeServing.request_base_url}
                      </div>
                      {nodeServing.suggested_urls.length > 1 && (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {nodeServing.suggested_urls.slice(1).map((url) => (
                            <button
                              key={url}
                              type="button"
                              className="rounded-full border border-border bg-secondary px-2 py-1 font-mono text-[11px] text-muted-foreground hover:text-foreground"
                              onClick={() => void copyText('Address', url)}
                            >
                              {url}
                            </button>
                          ))}
                        </div>
                      )}
                      {nodeServing.serving_warnings.length > 0 && (
                        <div className="mt-2 space-y-1">
                          {nodeServing.serving_warnings.map((warning) => (
                            <div key={warning} className="flex gap-1.5 rounded-md border border-amber-900/60 bg-amber-500/10 px-2 py-1 text-xs text-amber-200">
                              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                              <span>{warning}</span>
                            </div>
                          ))}
                        </div>
                      )}
                      <p className="mt-2 text-xs text-muted-foreground">
                        If another machine cannot connect, restart the backend with <code>--host 0.0.0.0</code> and allow the backend port in the firewall.
                      </p>
                    </div>

                    <div className="rounded-lg border border-border bg-background/30 p-3">
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Bearer token</span>
                        {nodeServingToken && (
                          <Button variant="ghost" size="sm" className="h-7 gap-1.5" onClick={() => void copyText('Token', nodeServingToken)}>
                            <Copy className="size-3.5" />
                            Copy
                          </Button>
                        )}
                      </div>
                      {nodeServingToken ? (
                        <Input className="font-mono text-xs" readOnly value={nodeServingToken} />
                      ) : (
                        <div className="rounded-md border border-border bg-secondary/30 px-3 py-2 text-sm text-muted-foreground">
                          {nodeServing.configured ? 'Configured; token value is hidden.' : 'No serving token configured.'}
                        </div>
                      )}
                      <div className="mt-3 flex flex-wrap gap-2">
                        <Button
                          size="sm"
                          className="gap-1.5"
                          disabled={savingNodeServing || !nodeServing.token_manageable || !nodeServing.secrets_key_configured}
                          onClick={() => void rotateNodeServingToken()}
                        >
                          {savingNodeServing ? <Loader2 className="size-3.5 animate-spin" /> : <KeyRound className="size-3.5" />}
                          {nodeServing.configured ? 'Rotate token' : 'Generate token'}
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={savingNodeServing || !nodeServing.token_manageable || !nodeServing.configured}
                          onClick={() => void disableNodeServingToken()}
                        >
                          Disable
                        </Button>
                      </div>
                      {!nodeServing.token_manageable && (
                        <p className="mt-2 text-xs text-muted-foreground">
                          This token comes from <code>{nodeServing.token_env}</code>; rotate it in the backend environment.
                        </p>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>

            {!settings.secrets_key_configured && (
              <div className="rounded-lg border border-amber-900/60 bg-amber-500/10 p-3 text-sm text-amber-200">
                <div className="flex gap-2">
                  <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                  <p>
                    Set <code>{settings.secrets_key_env}</code> before adding remote nodes. Node tokens are encrypted with the same backend key.
                  </p>
                </div>
              </div>
            )}

            <div className="grid gap-2 lg:grid-cols-[minmax(120px,0.8fr)_minmax(100px,0.55fr)_minmax(200px,1.2fr)_minmax(150px,0.9fr)_90px_90px_auto]">
              <Input
                value={remoteDraft.name}
                onChange={(e) => setRemoteDraft((d) => ({ ...d, name: e.target.value }))}
                placeholder="Node name"
                disabled={!settings.secrets_key_configured}
              />
              <Input
                value={remoteDraft.slug}
                onChange={(e) => setRemoteDraft((d) => ({ ...d, slug: e.target.value }))}
                placeholder="slug"
                disabled={!settings.secrets_key_configured}
              />
              <Input
                value={remoteDraft.base_url}
                onChange={(e) => setRemoteDraft((d) => ({ ...d, base_url: e.target.value }))}
                placeholder="http://192.168.1.50:8000"
                disabled={!settings.secrets_key_configured}
              />
              <Input
                type="password"
                value={remoteDraft.token}
                onChange={(e) => setRemoteDraft((d) => ({ ...d, token: e.target.value }))}
                placeholder="Node bearer token"
                disabled={!settings.secrets_key_configured}
              />
              <Input
                type="number"
                min={1}
                max={600}
                value={remoteDraft.timeout_seconds}
                onChange={(e) => setRemoteDraft((d) => ({ ...d, timeout_seconds: e.target.value }))}
                placeholder="timeout s"
                disabled={!settings.secrets_key_configured}
              />
              <Input
                type="number"
                min={0.016}
                max={10}
                step={0.1}
                value={remoteDraft.max_request_mb}
                onChange={(e) => setRemoteDraft((d) => ({ ...d, max_request_mb: e.target.value }))}
                placeholder="max MB"
                disabled={!settings.secrets_key_configured}
              />
              <Button
                className="gap-1.5"
                disabled={
                  !settings.secrets_key_configured ||
                  savingRemote === 'new' ||
                  !remoteDraft.name.trim() ||
                  !remoteDraft.base_url.trim() ||
                  !remoteDraft.token.trim()
                }
                onClick={() => void addRemoteNode()}
              >
                {savingRemote === 'new' ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                Add
              </Button>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-muted-foreground">
                Enabled nodes are queried by the backend; reachable chat models appear as <code>remote/&lt;node&gt;/&lt;model&gt;</code>.
              </p>
              <Button variant="outline" size="sm" className="gap-1.5" disabled={remoteLoading} onClick={() => void loadRemoteNodes()}>
                <RefreshCw className={cn('size-3.5', remoteLoading && 'animate-spin')} />
                Refresh
              </Button>
            </div>

            {remoteLoading && remoteNodes.length === 0 ? (
              <p className="text-sm text-muted-foreground">Loading remote nodes…</p>
            ) : remoteNodes.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border bg-secondary/20 p-4 text-sm text-muted-foreground">
                No remote nodes configured.
              </div>
            ) : (
              <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
                {remoteNodes.map((node) => (
                  <div key={node.id} className="rounded-lg border border-border bg-secondary/20 p-3">
                    <div className="mb-3 flex items-start gap-2">
                      {node.enabled ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-400" /> : <Lock className="mt-0.5 size-4 shrink-0 text-muted-foreground" />}
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium">{node.name}</div>
                        <div className="truncate font-mono text-xs text-muted-foreground">{node.base_url}</div>
                      </div>
                      <Badge variant="outline" className={cn(
                        node.enabled ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-border bg-secondary text-muted-foreground',
                      )}>
                        {node.enabled ? 'enabled' : 'disabled'}
                      </Badge>
                    </div>
                    <div className="mb-3 flex flex-wrap gap-1">
                      <Badge variant="secondary" className="font-mono text-[10px]">{node.slug}</Badge>
                      <Badge variant="outline" className="text-[10px]">{node.token_configured ? 'token saved' : 'token missing'}</Badge>
                      {node.last_status && <Badge variant="outline" className="text-[10px]">{node.last_status}</Badge>}
                      {node.last_latency_ms != null && <Badge variant="outline" className="text-[10px]">{formatLatency(node.last_latency_ms)}</Badge>}
                      {node.last_model_count != null && <Badge variant="outline" className="text-[10px]">{node.last_model_count} models</Badge>}
                      <Badge variant="outline" className="text-[10px]">{formatBytes(node.max_request_bytes)} max</Badge>
                    </div>
                    {node.last_error && <p className="mb-3 text-xs text-red-300">{node.last_error}</p>}
                    <div className="mb-3 grid grid-cols-[1fr_1fr_auto] gap-2">
                      <Input
                        type="number"
                        min={1}
                        max={600}
                        value={remotePolicyDrafts[node.id]?.timeout_seconds ?? String(node.timeout_seconds ?? 120)}
                        onChange={(e) => setRemotePolicyDrafts((prev) => ({
                          ...prev,
                          [node.id]: { ...(prev[node.id] ?? { max_request_mb: String((node.max_request_bytes ?? 1_048_576) / (1024 * 1024)) }), timeout_seconds: e.target.value },
                        }))}
                        className="h-8 text-xs"
                        aria-label={`${node.name} timeout seconds`}
                      />
                      <Input
                        type="number"
                        min={0.016}
                        max={10}
                        step={0.1}
                        value={remotePolicyDrafts[node.id]?.max_request_mb ?? String((node.max_request_bytes ?? 1_048_576) / (1024 * 1024))}
                        onChange={(e) => setRemotePolicyDrafts((prev) => ({
                          ...prev,
                          [node.id]: { ...(prev[node.id] ?? { timeout_seconds: String(node.timeout_seconds ?? 120) }), max_request_mb: e.target.value },
                        }))}
                        className="h-8 text-xs"
                        aria-label={`${node.name} max request MB`}
                      />
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-8"
                        disabled={savingRemote === `policy-${node.id}`}
                        onClick={() => void updateRemoteNodePolicy(
                          node,
                          remotePolicyDrafts[node.id]?.timeout_seconds ?? String(node.timeout_seconds ?? 120),
                          remotePolicyDrafts[node.id]?.max_request_mb ?? String((node.max_request_bytes ?? 1_048_576) / (1024 * 1024)),
                        )}
                      >
                        {savingRemote === `policy-${node.id}` ? 'Saving…' : 'Save'}
                      </Button>
                    </div>
                    <div className="mb-3 flex flex-wrap items-center gap-2">
                      <Input
                        type="password"
                        value={remoteTokenDrafts[node.id] ?? ''}
                        onChange={(e) => setRemoteTokenDrafts((prev) => ({ ...prev, [node.id]: e.target.value }))}
                        placeholder="Paste replacement token"
                        className="h-8 min-w-[180px] flex-1 text-xs"
                        disabled={savingRemote === `token-${node.id}`}
                      />
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-8"
                        disabled={savingRemote === `token-${node.id}` || !remoteTokenDrafts[node.id]?.trim()}
                        onClick={() => void rotateRemoteNodeToken(node)}
                      >
                        {savingRemote === `token-${node.id}` ? 'Saving…' : 'Rotate token'}
                      </Button>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <Switch
                        checked={node.enabled}
                        disabled={savingRemote === String(node.id)}
                        aria-label={`Toggle ${node.name}`}
                        onCheckedChange={(checked) => void toggleRemoteNode(node, checked)}
                      />
                      <div className="flex items-center gap-1.5">
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-8 gap-1.5"
                          disabled={savingRemote === `check-${node.id}`}
                          onClick={() => void checkRemoteNode(node)}
                        >
                          {savingRemote === `check-${node.id}` ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
                          Check
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          className="size-8 text-muted-foreground hover:text-destructive"
                          disabled={savingRemote === String(node.id)}
                          title="Remove remote node"
                          onClick={() => void removeRemoteNode(node)}
                        >
                          {savingRemote === String(node.id) ? <Loader2 className="size-4 animate-spin" /> : <Trash2 className="size-4" />}
                        </Button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {remoteEvents.length > 0 && (
              <div className="rounded-lg border border-border bg-secondary/15 p-3">
                <div className="mb-2 flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                  <ScrollText className="size-3.5" />
                  Recent remote activity
                </div>
                <div className="grid gap-1.5 sm:grid-cols-2 xl:grid-cols-3">
                  {remoteEvents.slice(0, 6).map((event) => (
                    <div key={event.id} className="rounded-md border border-border bg-background/30 px-2.5 py-2 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-foreground">{event.event}</span>
                        <Badge variant="outline" className={cn(
                          'text-[10px]',
                          event.status === 'ok' ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-red-900/60 bg-red-500/10 text-red-300',
                        )}>{event.status}</Badge>
                      </div>
                      <div className="mt-1 flex flex-wrap gap-1 text-muted-foreground">
                        <span>{event.node_slug ?? 'local node'}</span>
                        <span>{formatShortTime(event.created_at)}</span>
                        {event.latency_ms != null && <span>{formatLatency(event.latency_ms)}</span>}
                        {event.model_count != null && <span>{event.model_count} models</span>}
                      </div>
                      {event.error && <div className="mt-1 truncate text-red-300" title={event.error}>{event.error}</div>}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </section>

      <section className={cn('rounded-xl border border-border bg-card p-4', activeSection !== 'imports' && 'hidden')}>
        <details className={drawerClass}>
          <summary className={drawerSummaryClass}>
            <ChevronRight className="size-3.5 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
            <GitBranch className="size-4 shrink-0 text-primary" />
            <span className="min-w-0 flex-1">Import role or skill from GitHub</span>
            <Badge variant="secondary" className="shrink-0">review first</Badge>
          </summary>
          <div className="space-y-4 border-t border-border p-3">
            <div className="grid gap-3 lg:grid-cols-[220px_minmax(0,1fr)_auto]">
              <div className="flex rounded-lg border border-border bg-secondary/20 p-1">
                {(['role', 'skill'] as AgentImportKind[]).map((kind) => (
                  <button
                    key={kind}
                    type="button"
                    className={cn(
                      'flex-1 rounded-md px-3 py-2 text-sm font-medium capitalize transition-colors',
                      importKind === kind ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-secondary',
                    )}
                    onClick={() => {
                      setImportKind(kind)
                      setImportPreview(null)
                    }}
                  >
                    {kind}
                  </button>
                ))}
              </div>
              <Input
                value={importUrl}
                onChange={(e) => {
                  setImportUrl(e.target.value)
                  setImportPreview(null)
                }}
                placeholder="https://github.com/owner/repo/blob/main/path/file.md"
              />
              <Button className="gap-1.5" disabled={previewingImport || !importUrl.trim()} onClick={() => void previewGithubImport()}>
                {previewingImport ? <Loader2 className="size-3.5 animate-spin" /> : <GitBranch className="size-3.5" />}
                Preview
              </Button>
            </div>

            <div className="rounded-lg border border-amber-900/60 bg-amber-500/10 p-3 text-xs text-amber-200">
              <div className="flex gap-2">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                <p>
                  Imports fetch one markdown file into quarantine. Review warnings and diffs before installing; repo code is not cloned or executed.
                </p>
              </div>
            </div>

            {importPreview && (
              <div className="space-y-3 rounded-lg border border-border bg-secondary/20 p-3">
                <div className="flex flex-wrap items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold">{importPreview.name}</h3>
                      <Badge variant="outline" className="capitalize">{importPreview.kind}</Badge>
                      {importPreview.existing_source && <Badge variant="outline" className="border-amber-900/60 bg-amber-500/10 text-amber-300">replaces existing</Badge>}
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{importPreview.description}</p>
                  </div>
                  <Button className="gap-1.5" disabled={installingImport} onClick={() => void installGithubImport()}>
                    {installingImport ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                    Install
                  </Button>
                </div>

                <div className="grid gap-2 text-xs md:grid-cols-2">
                  <div className="space-y-2">
                    <div className="flex flex-wrap gap-1">
                      {importPreview.tools.length > 0
                        ? importPreview.tools.map((tool) => <Badge key={tool} variant="secondary" className="font-mono text-[10px]">{tool}</Badge>)
                        : <Badge variant="secondary" className="text-[10px]">does not narrow tools</Badge>}
                    </div>
                    {importPreview.arguments.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {importPreview.arguments.map((arg) => <Badge key={arg} variant="outline" className="font-mono text-[10px]">${arg}</Badge>)}
                      </div>
                    )}
                    {importPreview.model && <p className="text-muted-foreground"><span className="text-foreground">Model:</span> <span className="font-mono">{importPreview.model}</span></p>}
                    <p className="truncate text-muted-foreground" title={importPreview.source_url}>
                      <span className="text-foreground">Source:</span> <span className="font-mono">{importPreview.source_url}</span>
                    </p>
                    <p className="truncate text-muted-foreground" title={importPreview.quarantine_path}>
                      <span className="text-foreground">Quarantine:</span> <span className="font-mono">{importPreview.quarantine_path}</span>
                    </p>
                  </div>
                  <div className="space-y-1">
                    {importPreview.warnings.map((warning) => (
                      <div key={warning} className="rounded-md border border-amber-900/50 bg-amber-500/10 px-2 py-1.5 text-amber-200">
                        {warning}
                      </div>
                    ))}
                  </div>
                </div>

                {importPreview.diff && (
                  <details className={drawerClass}>
                    <summary className={drawerSummaryClass}>
                      <ChevronRight className="size-3.5 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
                      <span className="min-w-0 flex-1">Diff against installed item</span>
                    </summary>
                    <pre className="max-h-72 overflow-auto border-t border-border p-3 text-[11px] leading-relaxed text-muted-foreground">
                      {importPreview.diff}
                    </pre>
                  </details>
                )}
              </div>
            )}
          </div>
        </details>
      </section>

      <section className={cn('rounded-xl border border-border bg-card p-4', activeSection !== 'roles' && 'hidden')}>
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <UserRound className="size-4 text-primary" />
            <h2 className="text-base font-semibold">Agent roles</h2>
            <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">
              {roles?.roles.length ?? 0} installed
            </Badge>
          </div>
          <Button variant="outline" size="sm" className="gap-1.5" disabled={rolesLoading} onClick={() => void loadRoles()}>
            <RefreshCw className={cn('size-3.5', rolesLoading && 'animate-spin')} />
            Refresh
          </Button>
        </div>

        <p className="mb-3 text-xs text-muted-foreground">
          Roles are markdown personas for delegation and team runs. Curated roles install into <code>{roles?.roles_dir ?? 'AIDIR_AGENT_ROLES_DIR'}</code>.
        </p>

        {rolesLoading && !roles ? (
          <p className="text-sm text-muted-foreground">Loading roles…</p>
        ) : roles ? (
          <div className="space-y-4">
            {Object.keys(roles.errors).length > 0 && (
              <div className="rounded-lg border border-amber-900/60 bg-amber-500/10 p-3 text-sm text-amber-200">
                <div className="mb-1 flex items-center gap-2 font-medium">
                  <AlertTriangle className="size-4" />
                  Some local role files did not load
                </div>
                <div className="space-y-1 text-xs">
                  {Object.entries(roles.errors).map(([path, error]) => (
                    <div key={path}><span className="font-mono">{path}</span>: {error}</div>
                  ))}
                </div>
              </div>
            )}

            <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
              {roles.roles.map((role) => (
                <div key={role.name} className="flex min-w-0 flex-col gap-2 rounded-lg border border-border bg-secondary/20 p-3">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="min-w-0 flex-1 truncate text-sm font-medium">{role.name}</span>
                    <Badge variant="secondary" className="shrink-0">{role.tools.length} tools</Badge>
                  </div>
                  <p className="text-xs leading-relaxed text-muted-foreground">{role.description}</p>
                  <div className="flex flex-wrap gap-1">
                    {role.tools.map((tool) => <Badge key={tool} variant="secondary" className="font-mono text-[10px]">{tool}</Badge>)}
                  </div>
                  {role.model && <p className="text-xs text-muted-foreground"><span className="text-foreground">Model:</span> <span className="font-mono">{role.model}</span></p>}
                  {role.source && <p className="mt-auto truncate font-mono text-[11px] text-muted-foreground" title={role.source}>{role.source}</p>}
                </div>
              ))}
            </div>

            {roleCatalog.length > 0 && (
              <details className={drawerClass}>
                <summary className={drawerSummaryClass}>
                  <ChevronRight className="size-3.5 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
                  <span className="min-w-0 flex-1">Reviewed starter roles</span>
                  <Badge variant="secondary" className="shrink-0">{roleCatalog.length} roles</Badge>
                </summary>
                <div className="space-y-3 border-t border-border p-3">
                  <p className="text-xs text-muted-foreground">
                    Project-reviewed personas inspired by common open-source agent workflows. Installed roles can be edited locally.
                  </p>
                  <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                    {roleCatalog.map((entry) => (
                      <div key={entry.key} className="flex flex-col gap-2 rounded-lg border border-border bg-secondary/20 p-3">
                        <div className="flex items-center gap-2">
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-sm font-medium">{entry.name}</span>
                            <span className="block text-xs text-muted-foreground">{entry.description}</span>
                          </span>
                          <Badge variant="outline" className="shrink-0 capitalize">{entry.category}</Badge>
                        </div>
                        {entry.note && <p className="text-[11px] text-muted-foreground">{entry.note}</p>}
                        <div className="flex flex-wrap gap-1">
                          {entry.tools.map((tool) => <Badge key={tool} variant="secondary" className="font-mono text-[10px]">{tool}</Badge>)}
                        </div>
                        <div className="mt-auto flex items-center justify-between gap-2">
                          <span className="truncate text-[11px] text-muted-foreground" title={`${entry.license} · ${entry.source_url}`}>
                            {entry.license}
                          </span>
                          {entry.installed ? (
                            <Badge variant="outline" className="border-emerald-900/50 bg-emerald-500/10 text-emerald-300">added</Badge>
                          ) : (
                            <Button
                              size="sm"
                              className="gap-1.5"
                              disabled={installingRole === entry.key}
                              onClick={() => void installRole(entry)}
                            >
                              {installingRole === entry.key ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                              Add
                            </Button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </details>
            )}
          </div>
        ) : (
          <div className="rounded-lg border border-dashed border-border bg-secondary/20 p-4 text-sm text-muted-foreground">
            Could not load roles.
          </div>
        )}
      </section>

      <section className={cn('rounded-xl border border-border bg-card p-4', activeSection !== 'skills' && 'hidden')}>
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <ScrollText className="size-4 text-primary" />
            <h2 className="text-base font-semibold">Agent skills</h2>
            <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">
              {skills?.skills.length ?? 0} available
            </Badge>
          </div>
          <Button variant="outline" size="sm" className="gap-1.5" disabled={skillsLoading} onClick={() => void reloadSkills()}>
            <RefreshCw className={cn('size-3.5', skillsLoading && 'animate-spin')} />
            Reload
          </Button>
        </div>

        <p className="mb-3 text-xs text-muted-foreground">
          Skills are focused SKILL.md instruction packs the agent can load with <code>use_skill</code>. Local skills live in <code>{skills?.skills_dir ?? 'AIDIR_SKILLS_DIR'}</code>.
        </p>

        {skillsLoading && !skills ? (
          <p className="text-sm text-muted-foreground">Loading skills…</p>
        ) : skills ? (
          <div className="space-y-4">
            {Object.keys(skills.errors).length > 0 && (
              <div className="rounded-lg border border-amber-900/60 bg-amber-500/10 p-3 text-sm text-amber-200">
                <div className="mb-1 flex items-center gap-2 font-medium">
                  <AlertTriangle className="size-4" />
                  Some local skill files did not load
                </div>
                <div className="space-y-1 text-xs">
                  {Object.entries(skills.errors).map(([path, error]) => (
                    <div key={path}><span className="font-mono">{path}</span>: {error}</div>
                  ))}
                </div>
              </div>
            )}

            {skills.skills.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border bg-secondary/20 p-4 text-sm text-muted-foreground">
                No skills are available. Add a SKILL.md folder, then reload.
              </div>
            ) : (
              <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
                {skills.skills.map((skill) => (
                  <div key={skill.name} className="flex min-w-0 flex-col gap-2 rounded-lg border border-border bg-secondary/20 p-3">
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium">{skill.name}</div>
                      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{skill.description}</p>
                    </div>
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap gap-1">
                        {skill.allowed_tools.length > 0
                          ? skill.allowed_tools.map((tool) => <Badge key={tool} variant="secondary" className="font-mono text-[10px]">{tool}</Badge>)
                          : <Badge variant="secondary" className="text-[10px]">does not narrow tools</Badge>}
                      </div>
                      {skill.arguments.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {skill.arguments.map((arg) => <Badge key={arg} variant="outline" className="font-mono text-[10px]">${arg}</Badge>)}
                        </div>
                      )}
                    </div>
                    {skill.source && (
                      <div className="mt-auto truncate font-mono text-[11px] text-muted-foreground" title={skill.source}>
                        {skill.source}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {skillCatalog.length > 0 && (
              <details className={drawerClass}>
                <summary className={drawerSummaryClass}>
                  <ChevronRight className="size-3.5 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
                  <span className="min-w-0 flex-1">Reviewed starter skills</span>
                  <Badge variant="secondary" className="shrink-0">{skillCatalog.length} skills</Badge>
                </summary>
                <div className="space-y-3 border-t border-border p-3">
                  <p className="text-xs text-muted-foreground">
                    Project-reviewed instruction packs for common agent workflows. Installed skills can be edited locally.
                  </p>
                  <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                    {skillCatalog.map((entry) => (
                      <div key={entry.key} className="flex flex-col gap-2 rounded-lg border border-border bg-secondary/20 p-3">
                        <div className="flex items-center gap-2">
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-sm font-medium">{entry.name}</span>
                            <span className="block text-xs text-muted-foreground">{entry.description}</span>
                          </span>
                          <Badge variant="outline" className="shrink-0 capitalize">{entry.category}</Badge>
                        </div>
                        {entry.note && <p className="text-[11px] text-muted-foreground">{entry.note}</p>}
                        <div className="flex flex-wrap gap-1">
                          {entry.allowed_tools.map((tool) => <Badge key={tool} variant="secondary" className="font-mono text-[10px]">{tool}</Badge>)}
                        </div>
                        {entry.arguments.length > 0 && (
                          <div className="flex flex-wrap gap-1">
                            {entry.arguments.map((arg) => <Badge key={arg} variant="outline" className="font-mono text-[10px]">${arg}</Badge>)}
                          </div>
                        )}
                        <div className="mt-auto flex items-center justify-between gap-2">
                          <span className="truncate text-[11px] text-muted-foreground" title={`${entry.license} · ${entry.source_url}`}>
                            {entry.license}
                          </span>
                          {entry.installed ? (
                            <Badge variant="outline" className="border-emerald-900/50 bg-emerald-500/10 text-emerald-300">added</Badge>
                          ) : (
                            <Button
                              size="sm"
                              className="gap-1.5"
                              disabled={installingSkill === entry.key}
                              onClick={() => void installSkill(entry)}
                            >
                              {installingSkill === entry.key ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                              Add
                            </Button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </details>
            )}
          </div>
        ) : (
          <div className="rounded-lg border border-dashed border-border bg-secondary/20 p-4 text-sm text-muted-foreground">
            Could not load skills.
          </div>
        )}
      </section>

      <section className={cn('rounded-xl border border-border bg-card p-4', activeSection !== 'mcp' && 'hidden')}>
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <Wrench className="size-4 text-primary" />
            <h2 className="text-base font-semibold">MCP servers</h2>
            <Badge variant="outline" className="border-border bg-secondary text-muted-foreground">
              {mcpServers.length} configured
            </Badge>
          </div>
          <Button
            variant="outline"
            size="sm"
            className="gap-1.5"
            disabled={refreshingMcp}
            onClick={() => void refreshMcp()}
          >
            <RefreshCw className={cn('size-3.5', refreshingMcp && 'animate-spin')} />
            Refresh
          </Button>
        </div>

        {mcpLoading ? (
          <p className="text-sm text-muted-foreground">Loading MCP servers…</p>
        ) : mcpServers.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border bg-secondary/20 p-4 text-sm text-muted-foreground">
            No MCP servers configured. Add `backend/mcp_servers.json` or set `AIDIR_MCP_CONFIG`, then refresh.
          </div>
        ) : (
          <div className="divide-y divide-border overflow-hidden rounded-lg border border-border">
            {mcpServers.map((server) => {
              const status = mcpStatus(server)
              const toolsForServer = mcpToolsForServer(server.name)
              const mutatingCount = toolsForServer.filter((tool) => tool.mutates).length
              const readOnlyCount = toolsForServer.length - mutatingCount
              const expanded = !!expandedMcp[server.name]
              return (
                <div key={server.name} className="bg-secondary/20 p-3">
                  <div className="flex flex-wrap items-center gap-3">
                    <button
                      type="button"
                      className="flex min-w-0 flex-1 items-center gap-2 text-left"
                      onClick={() => setExpandedMcp((prev) => ({ ...prev, [server.name]: !expanded }))}
                    >
                      {expanded ? <ChevronDown className="size-4 shrink-0 text-muted-foreground" /> : <ChevronRight className="size-4 shrink-0 text-muted-foreground" />}
                      <span className="min-w-0">
                        <span className="block truncate text-sm font-medium">{server.name}</span>
                        <span className="block truncate font-mono text-xs text-muted-foreground">
                          {[server.command, ...server.args].join(' ')}
                        </span>
                      </span>
                    </button>
                    <Badge variant="outline" className={status.tone}>{status.label}</Badge>
                    <Badge variant="secondary">{server.tool_count} tools</Badge>
                    {mutatingCount > 0 && (
                      <Badge variant="outline" className="border-amber-900/60 bg-amber-500/10 text-amber-200">
                        {mutatingCount} mutating
                      </Badge>
                    )}
                    {readOnlyCount > 0 && (
                      <Badge variant="outline" className="border-emerald-900/50 bg-emerald-500/10 text-emerald-200">
                        {readOnlyCount} read-only
                      </Badge>
                    )}
                    <Switch
                      checked={server.enabled}
                      disabled={savingMcp === server.name}
                      aria-label={`Toggle ${server.name}`}
                      onCheckedChange={(checked) => void toggleMcp(server, checked)}
                    />
                    <Button
                      size="icon"
                      variant="ghost"
                      className="size-8 shrink-0 text-muted-foreground hover:text-destructive"
                      disabled={savingMcp === server.name}
                      aria-label={`Remove ${server.name}`}
                      onClick={() => void removeServer(server.name)}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                  {server.error && (
                    <div className="mt-3 rounded-md border border-red-900/60 bg-red-950/30 px-3 py-2 text-xs text-red-300">
                      {server.error}
                    </div>
                  )}
                  {expanded && (
                    <div className="mt-3 flex flex-wrap gap-1.5 pl-6">
                      {toolsForServer.length > 0
                        ? toolsForServer.map((tool) => (
                            <Badge
                              key={tool.name}
                              variant="outline"
                              className={cn(
                                'max-w-full font-mono',
                                tool.mutates && 'border-amber-900/60 bg-amber-500/10 text-amber-200'
                              )}
                            >
                              {tool.name}{tool.mutates ? ' · mutating' : ''}
                            </Badge>
                          ))
                        : <span className="text-xs text-muted-foreground">No registered tools for this server.</span>}
                    </div>
                  )}
                  {expanded && mutatingCount > 0 && (
                    <div className="mt-3 ml-6 rounded-md border border-amber-900/60 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                      Mutating MCP tools can change external state and require approval in guarded surfaces.
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}

        {catalog.length > 0 && (
          <details className={cn(drawerClass, 'mt-5')}>
            <summary className={drawerSummaryClass}>
              <ChevronRight className="size-3.5 shrink-0 text-muted-foreground transition-transform group-open:rotate-90" />
              <span className="min-w-0 flex-1">Recommended servers</span>
              <Badge variant="secondary" className="shrink-0">{catalog.length} servers</Badge>
            </summary>
            <div className="space-y-3 border-t border-border p-3">
              <p className="text-xs text-muted-foreground">
                Catalog servers are added disabled. Enabling one starts an unsandboxed process on this machine, so only install tools you trust.
              </p>
              <div className="grid gap-2 sm:grid-cols-2">
                {catalog.map((entry) => (
                  <div key={entry.key} className="flex flex-col gap-2 rounded-lg border border-border bg-secondary/20 p-3">
                    <div className="flex items-center gap-2">
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">{entry.name}</span>
                        <span className="block text-xs text-muted-foreground">{entry.description}</span>
                      </span>
                      <Badge variant="outline" className="shrink-0 capitalize">{entry.category}</Badge>
                    </div>
                    {entry.note && <p className="text-[11px] text-muted-foreground">{entry.note}</p>}
                    {!entry.installed && entry.env.map((name) => (
                      <Input
                        key={name}
                        type="password"
                        placeholder={name}
                        value={envDrafts[entry.key]?.[name] ?? ''}
                        onChange={(e) => setEnvDrafts((d) => ({ ...d, [entry.key]: { ...d[entry.key], [name]: e.target.value } }))}
                      />
                    ))}
                    {!entry.installed && (
                      <label className="flex items-start gap-2 rounded-md border border-amber-900/50 bg-amber-500/10 px-2.5 py-2 text-[11px] leading-relaxed text-amber-200">
                        <input
                          type="checkbox"
                          className="mt-0.5 accent-[var(--primary)]"
                          checked={!!mcpTrust[entry.key]}
                          onChange={(e) => setMcpTrust((d) => ({ ...d, [entry.key]: e.target.checked }))}
                        />
                        <span>I trust this server source and understand enabling it will run host code outside the sandbox.</span>
                      </label>
                    )}
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-[11px] text-muted-foreground">{[entry.command, ...entry.args].join(' ')}</span>
                      {entry.installed ? (
                        <Badge variant="outline" className="border-emerald-900/50 bg-emerald-500/10 text-emerald-300">added</Badge>
                      ) : (
                        <Button
                          size="sm"
                          className="gap-1.5"
                          disabled={installing === entry.key || !mcpTrust[entry.key] || entry.env.some((n) => !(envDrafts[entry.key]?.[n]))}
                          onClick={() => void installFromCatalog(entry)}
                        >
                          {installing === entry.key ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                          Add
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </details>
        )}
      </section>
        </div>
      </div>
    </main>
  )
}
