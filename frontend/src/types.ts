export interface Model {
  id: string
  label: string
  provider: 'ollama' | 'openai' | 'anthropic' | 'gemini'
  type: 'local' | 'cloud'
  available: boolean
}

export type SourceStatus = 'streaming' | 'done' | 'error'

export interface SourceState {
  text: string
  status: SourceStatus
}

export interface CouncilState {
  phase: 'members' | 'judge' | 'done'
  memberOrder: string[]
  judgeId: string
  members: Record<string, SourceState>
  judge: SourceState
}

export interface Message {
  role: 'user' | 'assistant'
  content: string
  model_id?: string | null
  // present only on a live council turn; history renders just `content`
  council?: CouncilState
}

export interface Conversation {
  id: number
  title: string
  model_id: string | null
  created_at: number
  messages?: Message[]
}

export interface StreamEvent {
  type: 'token' | 'done' | 'error' | 'status'
  source: string
  text: string
  data: Record<string, unknown>
}

export interface Settings {
  ollama_host: string
  ollama_reachable: boolean
  providers: Record<string, boolean>
}
