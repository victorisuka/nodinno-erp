import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate } from 'react-router'
import { Icon } from '@/components/Icon'
import { Logo } from '@/components/Logo'
import { InShell } from '@/components/shell-context'
import { ErrorMessage } from '@/components/ui'
import { useActiveOrganisation, useChosen } from '@/features/account/store'
import { useLogout } from '@/features/account/useLogout'
import type { MenuGroup } from '@/features/admin/api'
import type { Me } from '@/features/auth/api'
import { cn } from '@/lib/utils'
import { currentRoute, iconOf, orderGroups, plain, sectionsOf } from './nav'
import { useShell } from './store'

/** Cadre de l'application : menu à gauche, contexte et compte en haut, écran au centre. */
export function AppShell({
  me, groups = [], home, banner, tools, children,
}: {
  me: Me
  /** Écrans du menu, déjà filtrés par le serveur. Vide : barre du haut seule. */
  groups?: MenuGroup[]
  home: { to: string; label: string }
  banner?: ReactNode
  /** Éléments propres au contexte (établissement, notifications). */
  tools?: ReactNode
  children: ReactNode
}) {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const { hidden, toggleHidden } = useShell()
  // Le tiroir du téléphone se referme de lui-même dès qu'on change d'écran.
  const [drawer, setDrawer] = useState<string | null>(null)
  const opened = drawer === pathname
  const menu = groups.length > 0

  useEffect(() => {
    if (!opened) return
    const close = (event: globalThis.KeyboardEvent) => event.key === 'Escape' && setDrawer(null)
    document.addEventListener('keydown', close)
    return () => document.removeEventListener('keydown', close)
  }, [opened])

  return (
    <InShell value>
      <a href="#contenu" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded focus:bg-white focus:px-4 focus:py-2 focus:shadow-pop">
        {t('shell.skip')}
      </a>
      <div className="flex min-h-dvh">
        {menu && (
          <>
            {opened && <div aria-hidden="true" className="fixed inset-0 z-30 bg-neutral-950/40 lg:hidden" onClick={() => setDrawer(null)} />}
            <aside id="menu"
              className={cn(
                'fixed inset-y-0 left-0 z-40 flex w-72 flex-col border-r border-neutral-200 bg-white transition-transform print:hidden',
                'lg:sticky lg:top-0 lg:z-10 lg:h-dvh lg:w-64 lg:shrink-0 lg:visible lg:translate-x-0',
                opened ? 'translate-x-0 shadow-pop' : 'invisible -translate-x-full',
                hidden && 'lg:hidden',
              )}>
              <Sidebar groups={groups} home={home} />
            </aside>
          </>
        )}
        <div className="flex min-w-0 flex-1 flex-col">
          {banner}
          <header className="sticky top-0 z-20 flex h-16 items-center gap-2 border-b border-neutral-200 bg-white px-3 sm:gap-3 sm:px-5 print:hidden">
            {menu && (
              <>
                <IconButton className="lg:hidden" icon="menu" label={t('shell.openMenu')} expanded={opened} onClick={() => setDrawer(pathname)} />
                <IconButton className="hidden lg:inline-flex" icon="menu" label={t(hidden ? 'shell.showMenu' : 'shell.hideMenu')} expanded={!hidden} onClick={toggleHidden} />
              </>
            )}
            <Link to={home.to} aria-label={home.label} className={cn(menu && !hidden && 'lg:hidden', menu && 'hidden sm:block')}>
              <Logo />
            </Link>
            <div className="flex min-w-0 flex-1 items-center justify-end gap-2 sm:gap-3">
              {tools}
              <Account me={me} />
            </div>
          </header>
          <div id="contenu" tabIndex={-1} className="flex-1 outline-none">{children}</div>
        </div>
      </div>
    </InShell>
  )
}

function IconButton({ icon, label, expanded, className, onClick }: {
  icon: 'menu'; label: string; expanded: boolean; className?: string; onClick: () => void
}) {
  return (
    <button type="button" aria-label={label} title={label} aria-expanded={expanded} aria-controls="menu" onClick={onClick}
      className={cn('inline-flex size-10 shrink-0 items-center justify-center rounded text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900', className)}>
      <Icon name={icon} />
    </button>
  )
}

const ITEM = 'relative flex items-center gap-3 rounded px-3 py-2 text-sm'
const itemLook = (active: boolean) =>
  active ? 'bg-brand-50 font-semibold text-brand-800' : 'text-neutral-700 hover:bg-neutral-100 hover:text-neutral-900'

function Sidebar({ groups, home }: { groups: MenuGroup[]; home: { to: string; label: string } }) {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const { open, setOpen } = useShell()
  const [search, setSearch] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const ordered = orderGroups(groups)
  const current = currentRoute(groups, pathname)
  const wanted = plain(search.trim())
  const matches = wanted
    ? ordered.flatMap((g) => g.items).filter((item) => plain(t(item.label)).includes(wanted))
    : []

  useEffect(() => {
    const focus = (event: globalThis.KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && input.current?.offsetParent) {
        event.preventDefault()
        input.current.focus()
      }
    }
    document.addEventListener('keydown', focus)
    return () => document.removeEventListener('keydown', focus)
  }, [])

  function go(event: KeyboardEvent) {
    if (event.key === 'Enter' && matches[0]) {
      setSearch('')
      navigate(matches[0].route)
    }
    if (event.key === 'Escape' && search) {
      event.stopPropagation()
      setSearch('')
    }
  }
  const entry = (item: MenuGroup['items'][number]) => (
    <li key={item.route}>
      <Link to={item.route} aria-current={item.route === current ? 'page' : undefined} onClick={() => setSearch('')}
        className={cn(ITEM, itemLook(item.route === current))}>
        <Icon name={iconOf(item.route)} className={item.route === current ? 'text-brand-600' : 'text-neutral-500'} />
        {t(item.label)}
      </Link>
    </li>
  )

  return (
    <>
      <div className="flex h-16 shrink-0 items-center px-5">
        <Link to={home.to} aria-label={home.label}><Logo /></Link>
      </div>
      <div className="relative px-3 pb-3">
        <Icon name="search" className="pointer-events-none absolute left-6 top-2.5 size-4 text-neutral-500" />
        <input ref={input} type="search" value={search} onChange={(e) => setSearch(e.target.value)} onKeyDown={go}
          aria-label={t('shell.search')} placeholder={t('shell.searchHint')}
          className="w-full rounded border border-neutral-200 bg-neutral-50 py-2 pl-9 pr-3 text-sm placeholder:text-neutral-500" />
      </div>
      <nav aria-label={t('shell.menu')} className="flex-1 space-y-4 overflow-y-auto px-3 pb-6">
        {wanted ? (
          matches.length > 0
            ? <ul className="space-y-0.5">{matches.map(entry)}</ul>
            : <p className="px-3 text-sm text-neutral-600">{t('shell.noScreen')}</p>
        ) : (
          <>
            <Link to={home.to} aria-current={pathname === home.to ? 'page' : undefined} className={cn(ITEM, itemLook(pathname === home.to))}>
              <Icon name="home" className={pathname === home.to ? 'text-brand-600' : 'text-neutral-500'} />
              {t('shell.home')}
            </Link>
            {ordered.map((group, index) => {
              const holds = group.items.some((item) => item.route === current)
              const expanded = open[group.module] ?? (index === 0 || holds)
              return (
                <section key={group.module}>
                  <h2>
                    <button type="button" aria-expanded={expanded} onClick={() => setOpen(group.module, !expanded)}
                      className="flex w-full items-center justify-between rounded px-3 py-1.5 text-left font-sans text-sm font-semibold text-neutral-900 hover:bg-neutral-100">
                      {t(`modules.${group.module}`)}
                      <Icon name="chevron" className={cn('size-4 text-neutral-500 transition-transform', expanded && 'rotate-90')} />
                    </button>
                  </h2>
                  {expanded && sectionsOf(group.items).map(({ section, items }) => (
                    <div key={section ?? 'autres'}>
                      {section && <p className="px-3 pb-1 pt-3 text-xs text-neutral-500">{t(`shell.sections.${section}`)}</p>}
                      <ul className="space-y-0.5">{items.map(entry)}</ul>
                    </div>
                  ))}
                </section>
              )
            })}
          </>
        )}
      </nav>
    </>
  )
}

/** Compte de la personne : profil, organisation, console, déconnexion. */
function Account({ me }: { me: Me }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const { choose } = useActiveOrganisation()
  const active = useChosen(me)
  const logout = useLogout()
  const name = `${me.first_name} ${me.last_name}`.trim()

  useEffect(() => {
    if (!open) return
    const outside = (event: MouseEvent) => !box.current?.contains(event.target as Node) && setOpen(false)
    document.addEventListener('mousedown', outside)
    return () => document.removeEventListener('mousedown', outside)
  }, [open])

  const row = 'flex w-full items-center gap-3 rounded px-3 py-2 text-left text-sm text-neutral-700 hover:bg-neutral-100 hover:text-neutral-900'
  return (
    <div ref={box} className="relative shrink-0" onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}>
      <button type="button" aria-expanded={open} aria-label={t('shell.account', { name })} onClick={() => setOpen(!open)}
        className="flex items-center gap-2.5 rounded p-1 hover:bg-neutral-100">
        <span aria-hidden="true" className="chamfer flex size-9 items-center justify-center bg-brand-700 text-sm font-semibold text-white [--cut:0.5rem]">
          {(me.first_name.charAt(0) + me.last_name.charAt(0)).toUpperCase()}
        </span>
        <span className="hidden max-w-40 text-left text-sm leading-tight md:block">
          <span className="block truncate font-semibold text-neutral-900">{name}</span>
          {active && <span className="block truncate text-xs text-neutral-600">{active.organisation_name}</span>}
        </span>
      </button>
      {open && (
        <div className="absolute right-0 top-full z-30 mt-2 w-64 rounded-xl border border-neutral-200 bg-white p-2 shadow-pop">
          <p className="border-b border-neutral-200 px-3 pb-2 pt-1 text-sm font-semibold md:hidden">{name}</p>
          <Link to="/profil" className={row} onClick={() => setOpen(false)}><Icon name="user" />{t('profile.title')}</Link>
          {active && me.organisations.length > 1 && (
            <button type="button" className={row} onClick={() => { choose(null); navigate('/') }}>
              <Icon name="building" />{t('home.switchOrganisation')}
            </button>
          )}
          {me.is_platform_staff && (
            <Link to="/console" className={row} onClick={() => setOpen(false)}><Icon name="shield" />{t('console.title')}</Link>
          )}
          <button type="button" className={row} disabled={logout.isPending} onClick={() => logout.mutate()}>
            <Icon name="logout" />{t('home.logout')}
          </button>
          <ErrorMessage error={logout.error} />
        </div>
      )}
    </div>
  )
}
