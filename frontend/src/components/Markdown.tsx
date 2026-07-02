import { cloneElement, createContext, createElement, isValidElement, memo, useContext, useId, useRef, useState } from 'react'
import type { AnchorHTMLAttributes, ImgHTMLAttributes, ReactElement, ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import type { GroundingSource } from '../types'
import 'highlight.js/styles/github-dark.css'

type CitationMap = Map<number, GroundingSource>

const CitationSourcesContext = createContext<GroundingSource[] | undefined>(undefined)
const CITATION_PATTERN = /\[(\d{1,3})\]/g
const MAX_DETAIL_CHARS = 900

export function CitationSourcesProvider({ sources, children }: { sources?: GroundingSource[]; children: ReactNode }) {
  return <CitationSourcesContext.Provider value={sources}>{children}</CitationSourcesContext.Provider>
}

function truncateDetail(text: string) {
  const compact = text.replace(/\s+/g, ' ').trim()
  if (compact.length <= MAX_DETAIL_CHARS) return compact
  return `${compact.slice(0, MAX_DETAIL_CHARS).trimEnd()}...`
}

function sourceDetail(source: GroundingSource) {
  if (source.kind === 'web') return source.snippet || source.text || source.url || source.source || ''
  return source.text || source.snippet || source.source || source.url || ''
}

function buildCitationMap(sources?: GroundingSource[]) {
  const map: CitationMap = new Map()
  sources?.forEach((source, index) => {
    if (source.kind === 'error') return
    const n = source.n ?? index + 1
    if (!map.has(n)) map.set(n, source)
  })
  return map
}

function CitationMarker({ n, source }: { n: number; source?: GroundingSource }) {
  const [open, setOpen] = useState(false)
  const [position, setPosition] = useState<{ top: number; left: number } | null>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const detailId = `${useId()}-citation-${n}`

  function show() {
    const rect = buttonRef.current?.getBoundingClientRect()
    if (rect) {
      const width = Math.min(320, window.innerWidth - 16)
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))
      setPosition({ top: rect.bottom + 6, left })
    }
    setOpen(true)
  }

  if (!source) {
    return (
      <span className="mx-0.5 rounded border border-border/80 bg-secondary/60 px-1 text-[0.72em] font-medium leading-none text-muted-foreground" aria-label={`Citation ${n}`}>
        [{n}]
      </span>
    )
  }

  const detail = truncateDetail(sourceDetail(source))
  return (
    <span className="relative inline-block whitespace-normal align-baseline">
      <button
        ref={buttonRef}
        type="button"
        className="mx-0.5 rounded border border-primary/40 bg-primary/10 px-1 text-[0.72em] font-semibold leading-none text-primary transition-colors hover:border-primary hover:bg-primary/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        aria-label={`Citation ${n}: ${source.title}`}
        aria-describedby={open ? detailId : undefined}
        onMouseEnter={show}
        onMouseLeave={() => setOpen(false)}
        onFocus={show}
        onBlur={() => setOpen(false)}
      >
        [{n}]
      </button>
      {open && position && (
        <span
          id={detailId}
          role="tooltip"
          className="pointer-events-none fixed z-50 block max-h-60 w-[min(20rem,calc(100vw-1rem))] overflow-auto rounded-md border border-border bg-popover p-3 text-left text-xs leading-relaxed text-popover-foreground shadow-xl"
          style={{ top: position.top, left: position.left }}
        >
          <span className="mb-1 block font-semibold text-foreground">{source.title}</span>
          {source.source || source.url ? (
            <span className="mb-1 block truncate font-mono text-[11px] text-muted-foreground">{source.url || source.source}</span>
          ) : null}
          {detail ? <span className="block text-muted-foreground">{detail}</span> : null}
        </span>
      )}
    </span>
  )
}

function renderCitationText(text: string, citations: CitationMap): ReactNode {
  const nodes: ReactNode[] = []
  let lastIndex = 0
  for (const match of text.matchAll(CITATION_PATTERN)) {
    const index = match.index ?? 0
    const rawN = Number(match[1])
    if (index > lastIndex) nodes.push(text.slice(lastIndex, index))
    nodes.push(<CitationMarker key={`${index}-${rawN}`} n={rawN} source={citations.get(rawN)} />)
    lastIndex = index + match[0].length
  }
  if (lastIndex === 0) return text
  if (lastIndex < text.length) nodes.push(text.slice(lastIndex))
  return nodes
}

function shouldSkipCitationChildren(type: unknown) {
  return type === 'a' || type === Link || type === 'code' || type === 'pre'
}

function renderCitationChildren(children: ReactNode, citations: CitationMap): ReactNode {
  if (typeof children === 'string') return renderCitationText(children, citations)
  if (Array.isArray(children)) {
    return children.map((child, index) => (
      <FragmentWithKey key={index}>{renderCitationChildren(child, citations)}</FragmentWithKey>
    ))
  }
  if (isValidElement(children) && !shouldSkipCitationChildren(children.type)) {
    const child = children as ReactElement<{ children?: ReactNode }>
    if (child.props.children == null) return child
    return cloneElement(child, undefined, renderCitationChildren(child.props.children, citations))
  }
  return children
}

function FragmentWithKey({ children }: { children: ReactNode }) {
  return <>{children}</>
}

type CitationTag = 'p' | 'li' | 'h1' | 'h2' | 'h3' | 'h4' | 'blockquote' | 'td' | 'th'

function CitationContent({ as, children }: { as: CitationTag; children?: ReactNode }) {
  const contextSources = useContext(CitationSourcesContext)
  const citations = buildCitationMap(contextSources)
  return createElement(as, null, renderCitationChildren(children, citations))
}

// Wrap code blocks with a copy button. rehype-highlight still colorizes the
// inner <code>, so we only decorate the surrounding <pre>.
function Pre({ children }: { children?: ReactNode }) {
  const ref = useRef<HTMLPreElement>(null)
  const [copied, setCopied] = useState(false)

  function copy() {
    const text = ref.current?.innerText ?? ''
    void navigator.clipboard.writeText(text).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 1200)
    })
  }

  return (
    <div className="md-codewrap group">
      <button
        onClick={copy}
        className="absolute right-2 top-2 z-10 rounded-md border border-border bg-secondary/80 px-2 py-0.5 text-[11px] text-muted-foreground opacity-0 backdrop-blur transition-opacity hover:text-foreground group-hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {copied ? 'copied' : 'copy'}
      </button>
      <pre ref={ref}>{children}</pre>
    </div>
  )
}

function Link(props: AnchorHTMLAttributes<HTMLAnchorElement>) {
  return <a {...props} target="_blank" rel="noreferrer" />
}

function Image(props: ImgHTMLAttributes<HTMLImageElement>) {
  const alt = props.alt ? `Image: ${props.alt}` : 'Image omitted'
  return <span className="rounded border border-border bg-secondary/60 px-1.5 py-0.5 text-xs text-muted-foreground">{alt}</span>
}

// Memoized: parsing + highlighting is the expensive part of a transcript
// re-render, and every finished message's text/sources props are stable — only
// the actively-streaming message should re-parse. Context-driven citation
// updates still propagate (context bypasses memo by design).
export const Markdown = memo(function Markdown({ text, sources }: { text: string; sources?: GroundingSource[] }) {
  const contextSources = useContext(CitationSourcesContext)
  const activeSources = sources ?? contextSources
  return (
    <CitationSourcesProvider sources={activeSources}>
      <div className="md">
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          rehypePlugins={[rehypeHighlight]}
          components={{
            a: Link,
            img: Image,
            pre: Pre,
            p: ({ children }) => <CitationContent as="p">{children}</CitationContent>,
            li: ({ children }) => <CitationContent as="li">{children}</CitationContent>,
            h1: ({ children }) => <CitationContent as="h1">{children}</CitationContent>,
            h2: ({ children }) => <CitationContent as="h2">{children}</CitationContent>,
            h3: ({ children }) => <CitationContent as="h3">{children}</CitationContent>,
            h4: ({ children }) => <CitationContent as="h4">{children}</CitationContent>,
            blockquote: ({ children }) => <CitationContent as="blockquote">{children}</CitationContent>,
            td: ({ children }) => <CitationContent as="td">{children}</CitationContent>,
            th: ({ children }) => <CitationContent as="th">{children}</CitationContent>,
          }}
        >
          {text}
        </ReactMarkdown>
      </div>
    </CitationSourcesProvider>
  )
})
