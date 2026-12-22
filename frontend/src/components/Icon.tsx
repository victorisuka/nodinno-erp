import { cn } from '@/lib/utils'

/** Tracés sur une grille de 24, trait de 1,75 ; angles vifs comme dans le logo. */
const PATHS = {
  home: 'M4 11 12 4l8 7v9h-5v-6H9v6H4z',
  calendar: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4',
  today: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4M9 15l2 2 4-4',
  bed: 'M3 6v13M3 16h18M21 19v-6l-3-3H3M7 10V8h4v2',
  key: 'M8 11a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM11 12l8-8M15.5 7.5l3 3',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM16 16l5 5',
  group: 'M9 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM3 20v-2l3-3h6l3 3v2M16 5.5a3 3 0 0 1 0 5M18 15l3 3v2',
  user: 'M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM4 21v-2l3-3h10l3 3v2',
  hourglass: 'M6 3h12M6 21h12M7 3v4l5 5 5-5V3M7 21v-4l5-5 5 5v4',
  tag: 'M4 4h8l8 8-8 8-8-8zM8 8h.01',
  sparkle: 'M12 3v5M12 16v5M3 12h5M16 12h5M6 6l2.5 2.5M15.5 15.5 18 18M18 6l-2.5 2.5M8.5 15.5 6 18',
  check: 'M5 12l5 5L19 7',
  checklist: 'M4 6l1.5 1.5L8 5M4 13l1.5 1.5L8 12M4 20l1.5 1.5L8 19M11 7h9M11 14h9M11 20h9',
  wrench: 'M20 7l-4 4-3-3 4-4a6 6 0 0 0-7 8l-7 7 2 2 7-7a6 6 0 0 0 8-7z',
  box: 'M4 8l8-4 8 4v9l-8 4-8-4zM4 8l8 4 8-4M12 12v9',
  shield: 'M12 3l8 3v6l-3 6-5 3-5-3-3-6V6z',
  moon: 'M19 15A8 8 0 0 1 9 5a8 8 0 1 0 10 10z',
  chart: 'M4 4v16h16M8 16v-4M12 16V8M16 16v-6',
  briefcase: 'M4 8h16v11H4zM9 8V5h6v3M4 13h16',
  invoice: 'M6 3h9l4 4v14H6zM9 9h3M9 13h7M9 17h7',
  wallet: 'M4 7h14l2 2v10H4zM4 7l12-3v3M15 14h5',
  coins: 'M9 5a5 5 0 1 0 0 10A5 5 0 0 0 9 5zM15 9.5a5 5 0 1 1-5 6',
  register: 'M4 13h16v7H4zM6 13l2-6h8l2 6M9 4h6v3M10 17h4',
  gift: 'M4 9h16v4H4zM6 13v7h12v-7M12 9v11M12 9 8 5M12 9l4-4',
  link: 'M10 14l4-4M8 11l-3 3a3.5 3.5 0 0 0 5 5l3-3M16 13l3-3a3.5 3.5 0 0 0-5-5l-3 3',
  mail: 'M4 6h16v12H4zM4 7l8 6 8-6',
  document: 'M6 3h9l4 4v14H6zM15 3v4h4',
  percent: 'M19 5 5 19M7 5a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM17 15a2 2 0 1 0 0 4 2 2 0 0 0 0-4z',
  building: 'M5 21V4h10v17M15 9h4v12M3 21h18M8 8h4M8 12h4M8 16h4',
  grid: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  settings: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4',
  history: 'M4 12a8 8 0 1 0 3-6L4 8M4 4v4h4M12 8v4l3 2',
  bell: 'M6 17V10a6 6 0 0 1 12 0v7l2 1H4zM10 21h4',
  menu: 'M4 7h16M4 12h16M4 17h16',
  close: 'M6 6l12 12M18 6 6 18',
  chevron: 'M9 6l6 6-6 6',
  plus: 'M12 5v14M5 12h14',
  arrivals: 'M14 4h5v16h-5M4 12h11M11 8l4 4-4 4',
  departures: 'M10 4H5v16h5M9 12h11M16 8l4 4-4 4',
  alert: 'M12 4 2.5 20h19zM12 10v4M12 17h.01',
  logout: 'M10 4H5v16h5M9 12h11M16 8l4 4-4 4',
  dot: 'M12 11v2M11 12h2',
} as const

export type IconName = keyof typeof PATHS

export function Icon({ name, className }: { name: IconName; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.75"
      strokeLinecap="square" strokeLinejoin="miter" className={cn('size-5 shrink-0', className)}>
      <path d={PATHS[name]} />
    </svg>
  )
}
