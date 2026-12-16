import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { Button } from './primitives'

export function WarehouseDialog({
  title,
  close,
  children,
}: {
  title: string
  close: () => void
  children: ReactNode
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current!
    element.showModal()
    return () => element.close()
  }, [])
  return (
    <dialog
      ref={dialog}
      onCancel={close}
      aria-label={title}
      className="m-auto max-h-[90dvh] w-[min(94vw,43rem)] overflow-auto rounded-2xl border border-border bg-card text-foreground shadow-xl backdrop:bg-black/60"
    >
      <header className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-border bg-card px-5 py-4">
        <h2 className="break-words text-xl font-semibold tracking-tight">{title}</h2>
        <Button variant="ghost" size="icon" aria-label="Close" onClick={close}>
          <X size={18} />
        </Button>
      </header>
      <div className="grid min-w-0 gap-4 p-5 text-sm">{children}</div>
    </dialog>
  )
}
