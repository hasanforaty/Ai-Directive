import type { CloudModel, Model } from '../types'

type DisplayModel = Pick<Model | CloudModel,
  'id' | 'label' | 'provider' | 'type' | 'free' | 'paid' | 'vision' | 'tools' | 'context_length' | 'upstream_provider' | 'route_tags' | 'provider_label'
> & Partial<Pick<Model, 'remote' | 'node_name' | 'node_slug' | 'node_model_id'>>

const PROVIDER_LABEL: Record<string, string> = {
  ollama: 'Ollama',
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  gemini: 'Gemini',
  openrouter: 'OpenRouter',
  agentrouter: 'AgentRouter',
}

export function providerLabel(provider: string): string {
  return PROVIDER_LABEL[provider] ?? provider.charAt(0).toUpperCase() + provider.slice(1)
}

export function shortModelId(id: string): string {
  return id.split('/').pop()?.split(':')[0] ?? id
}

export function formatContextLength(value: number | null | undefined): string | null {
  if (!value) return null
  if (value >= 1000) return `${Math.round(value / 1000)}k ctx`
  return `${value} ctx`
}

export function routeLabel(model: DisplayModel): string {
  if (model.remote) return `Remote · ${model.node_name || model.node_slug || 'node'}`
  if (model.provider === 'ollama' && model.type === 'local') return 'Local Ollama'
  if (model.provider === 'ollama') return 'Ollama Cloud'
  const upstream = model.upstream_provider && model.upstream_provider !== model.provider
    ? `${providerLabel(model.upstream_provider)} via `
    : ''
  return `${upstream}${model.provider_label ?? providerLabel(model.provider)}`
}

export function routeDetail(model: DisplayModel): string {
  const parts = [routeLabel(model), shortModelId(model.node_model_id || model.id)]
  if (model.free) parts.push('free')
  if (model.paid) parts.push('paid')
  return parts.join(' · ')
}

export function capabilityLabels(model: DisplayModel): string[] {
  return [
    model.free ? 'free' : null,
    model.paid ? 'paid' : null,
    model.tools ? 'tools' : null,
    model.vision ? 'vision' : null,
    formatContextLength(model.context_length),
  ].filter((item): item is string => Boolean(item))
}

const ROUTE_TAG_LABEL: Record<string, string> = {
  local: 'local',
  'remote-node': 'remote',
  direct: 'direct',
  gateway: 'gateway',
  hosted: 'hosted',
  private: 'private',
  'no-api-key': 'no key',
}

export function routeDecisionLabels(model: DisplayModel): string[] {
  return (model.route_tags ?? [])
    .map((tag) => ROUTE_TAG_LABEL[tag])
    .filter((label): label is string => Boolean(label))
}
