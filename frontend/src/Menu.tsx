import { useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react'
import { Icon } from './Icon'

export type MenuItem = { label: string; onClick?: () => void; href?: string; title?: string; danger?: boolean }

/** „⋯“-Knopf mit Aktionen. Natives Popover: liegt über allem, Klick daneben schließt; Pfeiltasten und Esc wie in Menüs üblich. */
export function Menu({ label, items, className }: { label: string; items: (MenuItem | false)[]; className: string }) {
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [place, setPlace] = useState<CSSProperties>({})
  const shown = items.filter((i) => i !== false)
  const entries = () => [...(menu.current?.querySelectorAll<HTMLElement>('[role=menuitem]') ?? [])]

  // Das Menü steht fest im Fenster; scrollt die Seite darunter weg, passt es nicht mehr zu seinem Knopf
  useEffect(() => {
    if (!open) return
    const hide = (e: Event) => {
      if (!(e.target instanceof Node && menu.current?.contains(e.target))) menu.current?.hidePopover()
    }
    window.addEventListener('scroll', hide, true)
    window.addEventListener('resize', hide)
    return () => {
      window.removeEventListener('scroll', hide, true)
      window.removeEventListener('resize', hide)
    }
  }, [open])

  function position() {
    const r = trigger.current!.getBoundingClientRect()
    const below = innerHeight - r.bottom - 12
    const above = r.top - 12
    const up = shown.length * 32 + 20 > below && above > below // 32 px je Eintrag
    setPlace({ right: innerWidth - r.right, maxHeight: up ? above : below, ...(up ? { bottom: innerHeight - r.top + 4 } : { top: r.bottom + 4 }) })
  }

  function close() {
    menu.current?.hidePopover()
    trigger.current?.focus() // selbst: Safari merkt sich angeklickte Knöpfe nicht als vorigen Fokus
  }

  function onKeyDown(e: KeyboardEvent) {
    const all = entries()
    const at = all.indexOf(document.activeElement as HTMLElement)
    const next = { ArrowDown: (at + 1) % all.length, ArrowUp: (at - 1 + all.length) % all.length, Home: 0, End: all.length - 1 }[e.key]
    if (next !== undefined) all[next].focus()
    else if (e.key === 'Escape') close()
    else if (e.key === 'Tab') return close() // Tab geht vom „⋯“-Knopf aus weiter
    else return
    e.preventDefault()
  }

  return (
    <>
      <button ref={trigger} type="button" popoverTarget={id} aria-haspopup="menu" aria-expanded={open} aria-label={label} title={label}
        className={`grid shrink-0 place-items-center rounded-sm ${className} ${open ? 'bg-gray-200' : ''}`}>
        <Icon name="more" />
      </button>
      <div ref={menu} id={id} popover="auto" role="menu" aria-label={label} onKeyDown={onKeyDown}
        onBeforeToggle={(e) => {
          if (e.newState === 'open') position()
          setOpen(e.newState === 'open')
        }}
        onToggle={(e) => e.newState === 'open' && entries()[0]?.focus()}
        style={place}
        className="inset-auto min-w-52 max-w-80 overflow-auto rounded-lg border border-gray-300 bg-white p-1 text-sm text-gray-900 shadow-xl">
        {open && shown.map(({ label, onClick, href, title, danger }) => {
          const props = {
            role: 'menuitem',
            tabIndex: -1,
            title,
            onClick: () => {
              close()
              onClick?.()
            },
            className: `block w-full rounded-sm px-3 py-1.5 text-left focus-visible:outline-none ${
              danger ? 'text-red-700 hover:bg-red-50 focus-visible:bg-red-50' : 'hover:bg-blue-50 focus-visible:bg-blue-50'}`,
          }
          return (
            <div key={label} role="none" className={danger ? 'mt-1 border-t border-dotted border-gray-300 pt-1' : undefined}>
              {href ? <a href={href} {...props}>{label}</a> : <button type="button" {...props}>{label}</button>}
            </div>
          )
        })}
      </div>
    </>
  )
}
