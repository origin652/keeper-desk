import { useEffect, useRef, useState } from 'react'
import { BookmarkPlus, MessageSquarePlus, Check } from 'lucide-react'

interface SelectionNotePopoverProps {
  onAddNote: (quote: string, source: string, comment: string) => void
}

interface FloatingSelection {
  quote: string
  source: string
  top: number
  left: number
}

export function SelectionNotePopover({ onAddNote }: SelectionNotePopoverProps) {
  const [sel, setSel] = useState<FloatingSelection | null>(null)
  const [annotating, setAnnotating] = useState(false)
  const [comment, setComment] = useState('')
  const popRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const handleMouseUp = (e: MouseEvent) => {
      if (popRef.current && popRef.current.contains(e.target as Node)) {
        return
      }

      window.setTimeout(() => {
        const selection = window.getSelection()
        if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
          setSel(null)
          setAnnotating(false)
          setComment('')
          return
        }

        const text = selection.toString().trim()
        if (text.length < 2) {
          setSel(null)
          return
        }

        const anchorNode = selection.anchorNode
        const el =
          anchorNode instanceof Element
            ? anchorNode
            : anchorNode?.parentElement ?? null
        const notable = el?.closest('[data-notable-source]') as HTMLElement | null
        if (!notable) {
          setSel(null)
          return
        }

        const rect = selection.getRangeAt(0).getBoundingClientRect()
        if (rect.width === 0 && rect.height === 0) {
          setSel(null)
          return
        }

        const source = notable.getAttribute('data-notable-source') || '对话记录'
        const clampedLeft = Math.max(
          130,
          Math.min(window.innerWidth - 150, rect.left + rect.width / 2)
        )
        const top = rect.top > 56 ? rect.top - 42 : rect.bottom + 8

        setSel({ quote: text, source, top, left: clampedLeft })
        setAnnotating(false)
        setComment('')
      }, 10)
    }

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSel(null)
        setAnnotating(false)
      }
    }

    document.addEventListener('mouseup', handleMouseUp)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mouseup', handleMouseUp)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [])

  useEffect(() => {
    if (annotating) {
      inputRef.current?.focus()
    }
  }, [annotating])

  if (!sel) return null

  const commit = (noteComment: string) => {
    onAddNote(sel.quote, sel.source, noteComment.trim())
    window.getSelection()?.removeAllRanges()
    setSel(null)
    setAnnotating(false)
    setComment('')
  }

  return (
    <div
      ref={popRef}
      className="selection-popover animate-entry"
      style={{ top: sel.top, left: sel.left }}
      onMouseDown={(e) => e.stopPropagation()}
    >
      {!annotating ? (
        <div className="selection-popover-row">
          <button className="sel-btn primary" onClick={() => commit('')}>
            <BookmarkPlus size={13} />
            记入笔记
          </button>
          <button className="sel-btn" onClick={() => setAnnotating(true)}>
            <MessageSquarePlus size={13} />
            加批注
          </button>
        </div>
      ) : (
        <form
          className="selection-popover-form"
          onSubmit={(e) => {
            e.preventDefault()
            commit(comment)
          }}
        >
          <input
            ref={inputRef}
            className="sel-input"
            placeholder="写一句批注（回车保存）…"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          <button type="submit" className="sel-btn primary">
            <Check size={13} />
          </button>
        </form>
      )}
    </div>
  )
}
