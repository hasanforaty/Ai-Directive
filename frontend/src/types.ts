export interface Model {
  id: string
  label: string
  provider: 'ollama' | 'openai' | 'anthropic' | 'gemini'
  type: 'local' | 'cloud'
  available: boolean
}

export interface Message {
  role: 'user' | 'assistant'
  content: string
  model_id?: string | null
}

export interface Conversation {
  id: number
  title: string
  model_id: string | null
  created_at: number
  messages?: Message[]
}

export interface StreamEvent {
  type: 'token' | 'done' | 'error'
  source: string
  text: string
  data: Record<string, unknown>
}

export interface Settings {
  ollama_host: string
  ollama_reachable: boolean
  providers: Record<string, boolean>
}
