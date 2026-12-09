import { useCallback, useEffect, useRef, useState } from 'react'
import { BookmarkPlus, MessageSquarePlus, Check, X } from 'lucide-react'

interface SelectionNotePopoverProps {
  onAddNote: (quote: string, source: string, comment: string) => void
}

interface FloatingSelection {
  quote: string
  source: string
  top: number
  left: number
  isMobile: boolean
}

export function SelectionNotePopover({ onAddNote }: SelectionNotePopoverProps) {
  const [sel, setSel] = useState<FloatingSelection | null>(null)
  const [annotating, setAnnotating] = useState(false)
  const [comment, setComment] = useState('')
  const popRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const annotatingRef = useRef(false)
  const debounceRef = useRef<number | null>(null)

  useEffect(() => {
    annotatingRef.current = annotating
  }, [annotating])

  const readSelectionNow = useCallback(() => {
    // While typing an annotation (especially on mobile where focusing the input clears text selection),
    // keep the captured quote alive until user submits or cancels.
    if (annotatingRef.current) return

    const selection = window.getSelection()
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
      setSel(null)
      return
    }

    const text = selection.toString().trim()
    if (text.length < 2) {
      setSel(null)
      return
    }

    const anchorNode = selection.anchorNode
    const focusNode = selection.focusNode
    const anchorEl =
      anchorNode instanceof Element ? anchorNode : anchorNode?.parentElement ?? null
    const focusEl =
      focusNode instanceof Element ? focusNode : focusNode?.parentElement ?? null

    if (
      (anchorEl && popRef.current?.contains(anchorEl)) ||
      (focusEl && popRef.current?.contains(focusEl))
    ) {
      return
    }

    const notable = (anchorEl?.closest('[data-notable-source]') ||
      focusEl?.closest('[data-notable-source]')) as HTMLElement | null
    if (!notable) {
      setSel(null)
      return
    }

    const range = selection.getRangeAt(0)
    const rect = range.getBoundingClientRect()
    if (rect.width === 0 && rect.height === 0) {
      setSel(null)
      return
    }

    const source = notable.getAttribute('data-notable-source') || '对话记录'
    const isMobile =
      window.innerWidth <= 900 ||
      window.matchMedia?.('(pointer: coarse)').matches === true
    const clampedLeft = Math.max(
      130,
      Math.min(window.innerWidth - 150, rect.left + rect.width / 2)
    )
    const top = rect.top > 56 ? rect.top - 42 : rect.bottom + 8

    setSel({ quote: text, source, top, left: clampedLeft, isMobile })
  }, [])

  useEffect(() => {
    const scheduleRead = (delayMs: number) => {
      if (debounceRef.current !== null) {
        window.clearTimeout(debounceRef.current)
      }
      debounceRef.current = window.setTimeout(() => {
        debounceRef.current = null
        readSelectionNow()
      }, delayMs)
    }

    const handleMouseUp = (e: MouseEvent) => {
      if (popRef.current && popRef.current.contains(e.target as Node)) return
      scheduleRead(15)
    }

    const handleTouchEnd = (e: TouchEvent) => {
      if (popRef.current && popRef.current.contains(e.target as Node)) return
      scheduleRead(80)
    }

    const handleSelectionChange = () => {
      if (annotatingRef.current) return
      scheduleRead(140)
    }

    const handlePointerDownOutside = (e: PointerEvent) => {
      if (annotatingRef.current && popRef.current && !popRef.current.contains(e.target as Node)) {
        setSel(null)
        setAnnotating(false)
        setComment('')
      }
    }

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSel(null)
        setAnnotating(false)
        setComment('')
      }
    }

    document.addEventListener('mouseup', handleMouseUp)
    document.addEventListener('touchend', handleTouchEnd, { passive: true })
    document.addEventListener('selectionchange', handleSelectionChange)
    document.addEventListener('pointerdown', handlePointerDownOutside)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      if (debounceRef.current !== null) {
        window.clearTimeout(debounceRef.current)
      }
      document.removeEventListener('mouseup', handleMouseUp)
      document.removeEventListener('touchend', handleTouchEnd)
      document.removeEventListener('selectionchange', handleSelectionChange)
      document.removeEventListener('pointerdown', handlePointerDownOutside)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [readSelectionNow])

  useEffect(() => {
    if (annotating) {
      window.setTimeout(() => inputRef.current?.focus(), 20)
    }
  }, [annotating])

  if (!sel) return null

  const dismiss = () => {
    window.getSelection()?.removeAllRanges()
    setSel(null)
    setAnnotating(false)
    setComment('')
  }

  const commit = (noteComment: string) => {
    onAddNote(sel.quote, sel.source, noteComment.trim())
    dismiss()
  }

  const snippet = sel.quote.length > 28 ? `${sel.quote.slice(0, 28)}…` : sel.quote

  return (
    <div
      ref={popRef}
      className={`selection-popover animate-entry ${sel.isMobile ? 'mobile-dock' : ''}`}
      style={sel.isMobile ? undefined : { top: sel.top, left: sel.left }}
      onMouseDown={(e) => {
        e.stopPropagation()
        if (!annotating) e.preventDefault()
      }}
      onTouchStart={(e) => e.stopPropagation()}
    >
      {sel.isMobile && (
        <div className="selection-mobile-preview">
          <span className="selection-mobile-quote">「{snippet}」</span>
          <button
            type="button"
            className="selection-mobile-close"
            onClick={dismiss}
            aria-label="关闭划词笔记栏"
          >
            <X size={14} />
          </button>
        </div>
      )}

      {!annotating ? (
        <div className="selection-popover-row">
          <button
            type="button"
            className="sel-btn primary"
            onPointerDown={(e) => {
              e.stopPropagation()
              e.preventDefault()
            }}
            onClick={() => commit('')}
          >
            <BookmarkPlus size={14} />
            记入笔记
          </button>
          <button
            type="button"
            className="sel-btn"
            onPointerDown={(e) => {
              e.stopPropagation()
              e.preventDefault()
            }}
            onClick={() => setAnnotating(true)}
          >
            <MessageSquarePlus size={14} />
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
            <Check size={14} />
            {sel.isMobile ? '保存' : ''}
          </button>
        </form>
      )}
    </div>
  )
}
