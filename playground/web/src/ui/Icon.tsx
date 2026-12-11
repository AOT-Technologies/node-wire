// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import {
  ArrowLeft, ArrowRight, ArrowUp, Ban, Book, Box, Braces, Building2, Check, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Circle,
  CircleAlert, CircleCheck, CircleDashed, CircleX, Clock, Copy, Download, Ellipsis, EllipsisVertical, ExternalLink,
  Eye, EyeOff, File, Filter, GitBranch, Globe, GripVertical, Info, KeyRound, LayoutGrid, List, LoaderCircle, Lock, Mail, Maximize,
  MessageCircleMore, MessageSquare, Minus, Network, Moon, PanelLeftClose, PanelLeftOpen, Paperclip, Pencil, Play, Plug, Plus, RefreshCw, RotateCcw, Search, Send, Settings,
  SlidersHorizontal, Sparkles, Square, Sun, Terminal, Trash, TriangleAlert, Upload, Users, WandSparkles, Workflow, X, Zap,
  type LucideIcon,
} from 'lucide-react';
import css from './Icon.module.css';

/** Theme toggle glyph from board 01: a circle with its right half filled. */
function ContrastGlyph(props: React.SVGProps<SVGSVGElement> & { size?: number; strokeWidth?: number }) {
  const { size = 24, strokeWidth = 2, ...rest } = props;
  return (
    <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round" {...rest}>
      <circle cx="12" cy="12" r="8" />
      <path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor" />
    </svg>
  );
}

/** lucide 1.x dropped brand marks; this is the former lucide "github" glyph (ISC). */
function GithubGlyph(props: React.SVGProps<SVGSVGElement> & { size?: number; strokeWidth?: number }) {
  const { size = 24, strokeWidth = 2, ...rest } = props;
  return (
    <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round" {...rest}>
      <path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.403 5.403 0 0 0 4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4" />
      <path d="M9 18c-4.51 2-5-2-7-2" />
    </svg>
  );
}

const ICONS = {
  plus: Plus,
  minus: Minus,
  x: X,
  check: Check,
  'chevron-down': ChevronDown,
  'chevron-up': ChevronUp,
  'chevron-right': ChevronRight,
  'chevron-left': ChevronLeft,
  'arrow-left': ArrowLeft,
  'arrow-right': ArrowRight,
  'arrow-up': ArrowUp,
  search: Search,
  sun: Sun,
  moon: Moon,
  github: GithubGlyph,
  contrast: ContrastGlyph,
  building: Building2,
  play: Play,
  square: Square,
  'rotate-ccw': RotateCcw,
  copy: Copy,
  trash: Trash,
  pencil: Pencil,
  'more-horizontal': Ellipsis,
  'more-vertical': EllipsisVertical,
  'external-link': ExternalLink,
  settings: Settings,
  sliders: SlidersHorizontal,
  send: Send,
  paperclip: Paperclip,
  braces: Braces,
  'alert-triangle': TriangleAlert,
  'alert-circle': CircleAlert,
  info: Info,
  ban: Ban,
  loader: LoaderCircle,
  globe: Globe,
  mail: Mail,
  file: File,
  upload: Upload,
  download: Download,
  filter: Filter,
  zap: Zap,
  workflow: Workflow,
  'message-square': MessageSquare,
  'message-circle-more': MessageCircleMore,
  network: Network,
  plug: Plug,
  users: Users,
  box: Box,
  sparkles: Sparkles,
  wand: WandSparkles,
  maximize: Maximize,
  layout: LayoutGrid,
  'panel-left-close': PanelLeftClose,
  'panel-left-open': PanelLeftOpen,
  eye: Eye,
  'eye-off': EyeOff,
  lock: Lock,
  key: KeyRound,
  refresh: RefreshCw,
  circle: Circle,
  'circle-check': CircleCheck,
  'circle-dashed': CircleDashed,
  'circle-x': CircleX,
  clock: Clock,
  'git-branch': GitBranch,
  grip: GripVertical,
  list: List,
  terminal: Terminal,
  book: Book,
} satisfies Record<string, LucideIcon | typeof GithubGlyph | typeof ContrastGlyph>;

export type IconName = keyof typeof ICONS;
export const ICON_NAMES = Object.keys(ICONS) as IconName[];

export interface IconProps {
  name: IconName;
  size?: 16 | 20 | 24;
  /** Accessible name. Without it the icon is decorative (aria-hidden). */
  label?: string;
  /** Spin (running state). Stops under prefers-reduced-motion. */
  spin?: boolean;
}

/** lucide icon at a token size, `currentColor`, stroke from `--nw-icon-stroke`. */
export function Icon({ name, size = 16, label, spin }: IconProps) {
  const C = ICONS[name];
  return (
    <C
      size={size}
      strokeWidth={1.8}
      className={css.icon}
      data-spin={spin ? 'true' : undefined}
      aria-hidden={label ? undefined : true}
      aria-label={label}
      role={label ? 'img' : undefined}
      focusable="false"
    />
  );
}
