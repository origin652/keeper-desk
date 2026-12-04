import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkCjkFriendly from 'remark-cjk-friendly'

interface MarkdownContentProps {
  content: string
  className?: string
}

export function MarkdownContent({ content, className = '' }: MarkdownContentProps) {
  return (
    <div className={`md-content ${className}`.trim()}>
      <ReactMarkdown remarkPlugins={[remarkGfm, remarkCjkFriendly]}>
        {content}
      </ReactMarkdown>
    </div>
  )
}
