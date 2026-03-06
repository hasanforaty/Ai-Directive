import type { AgentSession, Conversation, Message, SourceState } from '../types'

interface WorkspaceFile {
  path: string
  size: number
}

function cleanFilename(value: string) {
  const cleaned = value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)

  return cleaned || 'export'
}

function dateText(value?: number | null) {
  return value ? new Date(value * 1000).toLocaleString() : 'n/a'
}

function jsonBlock(value: unknown) {
  return ['```json', JSON.stringify(value, null, 2), '```'].join('\n')
}

function section(title: string, body: string | null | undefined) {
  return [`## ${title}`, '', body?.trim() || '_No content._'].join('\n')
}

function sourceLine(label: string, source?: SourceState) {
  const state = source ? ` (${source.status})` : ''
  return [`### ${label}${state}`, '', source?.text?.trim() || '_No content._'].join('\n')
}

function messageMarkdown(message: Message, index: number) {
  const title = message.role === 'user'
    ? `User ${index + 1}`
    : `Assistant ${index + 1}${message.model_id ? ` - ${message.model_id}` : ''}`

  if (message.council) {
    const council = message.council
    const parts = [
      `## ${title}`,
      '',
      `Council phase: ${council.phase}`,
      '',
      '### Members',
      '',
      ...council.memberOrder.map((id) => sourceLine(id, council.members[id])),
      '',
      sourceLine(`Judge - ${council.judgeId}`, council.judge),
    ]
    if (message.content.trim()) {
      parts.push('', section('Persisted answer', message.content))
    }
    return parts.join('\n')
  }

  return section(title, message.content)
}

export function conversationMarkdown(conversation: Conversation) {
  const messages = conversation.messages ?? []
  return [
    `# ${conversation.title || 'Conversation'}`,
    '',
    `- ID: ${conversation.id}`,
    `- Model: ${conversation.model_id || 'mixed'}`,
    `- Created: ${dateText(conversation.created_at)}`,
    `- Messages: ${messages.length}`,
    '',
    ...messages.map(messageMarkdown),
    '',
  ].join('\n')
}

export function agentMarkdown(session: AgentSession, files: WorkspaceFile[] = []) {
  const steps = session.steps ?? []
  const parts = [
    `# Agent run ${session.id}`,
    '',
    `- Goal: ${session.goal || 'n/a'}`,
    `- Model: ${session.model_id}`,
    `- Mode: ${session.mode}`,
    `- Status: ${session.status}`,
    `- Started: ${dateText(session.started_at)}`,
    `- Finished: ${dateText(session.finished_at)}`,
    `- Workspace: ${session.workspace || 'none'}`,
    '',
    section('Goal', session.goal),
    '',
    '## Steps',
    '',
  ]

  if (steps.length === 0) {
    parts.push('_No steps recorded._', '')
  } else {
    steps.forEach((step) => {
      parts.push(
        `### Step ${step.step}: ${step.action}`,
        '',
        `- Status: ${step.status}`,
        '',
        '#### Thought',
        '',
        step.thought?.trim() || '_No thought recorded._',
        '',
        '#### Action input',
        '',
        jsonBlock(step.action_input),
        '',
      )

      if (step.observation !== undefined) {
        parts.push('#### Observation', '', jsonBlock(step.observation), '')
      }
    })
  }

  if (session.answer) {
    parts.push(section('Answer', session.answer), '')
  }

  if (session.error) {
    parts.push(section('Error', session.error), '')
  }

  if (files.length > 0) {
    parts.push(
      '## Workspace files',
      '',
      ...files.map((file) => `- ${file.path} (${file.size} B)`),
      '',
    )
  }

  return parts.join('\n')
}

export function downloadMarkdown(markdown: string, filename: string) {
  const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.append(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

export function downloadConversationMarkdown(conversation: Conversation) {
  downloadMarkdown(
    conversationMarkdown(conversation),
    `conversation-${conversation.id}-${cleanFilename(conversation.title)}.md`,
  )
}

export function downloadAgentMarkdown(session: AgentSession, files: WorkspaceFile[] = []) {
  downloadMarkdown(
    agentMarkdown(session, files),
    `agent-run-${session.id}-${cleanFilename(session.goal)}.md`,
  )
}
