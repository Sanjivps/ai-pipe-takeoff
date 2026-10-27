/**
 * Contents of the ⌘K / Ctrl+K command palette (loaded on first open) (DESIGN_SYSTEM.md, Command palette): jump to a project, a sheet
 * ("P1.1"), a project tab or the Excel template, and run common actions (new project, add
 * drawings, review the next sheet, approve the takeoff, export, add a user, keyboard
 * shortcuts). Recent projects and sheets come first.
 *
 * Pages add or override actions with `useRegisterCommands` (command-store.ts). The palette's
 * data hooks only run while it is open.
 */
import { Command, defaultFilter } from 'cmdk';
import {
  ArrowRight,
  CheckCircle2,
  Clock3,
  CornerDownLeft,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  Keyboard,
  LayoutGrid,
  ListChecks,
  Plus,
  Search,
  Settings2,
  Upload,
  UserPlus,
  Users,
  Activity,
  Scale,
  Table2,
  FileDown,
} from 'lucide-react';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';

import { downloadExport, isApiError, type ExportFormat } from '@/api/client';
import { useProjects, useSheets } from '@/api/hooks';
import type { ProjectOut, SheetOut } from '@/api/types';
import { Kbd } from '@/components/ui/Kbd';
import { toast } from '@/components/ui/toast-store';
import { useAuth } from '@/features/auth/auth-context';
import { needsReview } from '@/features/projects/sheetModel';
import { cn } from '@/lib/cn';
import { displayTitle, sheetLabel } from '@/lib/sheetLabel';

import {
  APPROVE_KEYWORDS,
  setCommandPaletteOpen,
  useRegisteredCommands,
  type PaletteCommand,
} from './command-store';
import { useRecentItems, type RecentItem } from './recent-items';
import { useRouteContext } from './route-context';
import { openShortcutsDialog } from './shortcuts-store';

const SEP = '\u001f';

/** cmdk value: the visible text, then the id after a separator (values must be unique). */
function itemValue(item: Pick<PaletteCommand, 'id' | 'label' | 'hint'>): string {
  return `${item.label} ${item.hint ?? ''}`.trim() + SEP + item.id;
}

/** Below this an item only matches as a scattered subsequence ("Cedar" in "Export to Excel"). */
const MIN_SCORE = 0.1;
/**
 * Projects need a closer match: their name and client are long, so a short action word finds a
 * scattered subsequence in nearly every row ("appro" in "Harbor Point … Fire Protection").
 */
const PROJECT_MIN_SCORE = 0.2;

/**
 * How well `item` matches `search` (0–1), on the label, hint and keywords, never on ids. A match
 * on the label alone beats the same match found only in the hint or keywords.
 */
function scoreItem(item: Pick<PaletteCommand, 'label' | 'hint' | 'keywords'>, search: string) {
  const label = defaultFilter(item.label, search);
  const full = defaultFilter(
    `${item.label} ${item.hint ?? ''}`.trim(),
    search,
    item.keywords?.filter(Boolean),
  );
  return Math.max(label, full * 0.9);
}

const GROUP_ORDER = ['Actions', 'Tools', 'Go to', 'Sheets', 'Projects', 'General'];
const groupRank = (group: string) =>
  GROUP_ORDER.includes(group) ? GROUP_ORDER.indexOf(group) : GROUP_ORDER.length;

/**
 * Groups in display order. With no search: the fixed order above. While searching: items
 * scoring below `MIN_SCORE` are dropped, items sort by score within their group (ties keep
 * their order) and groups by their best item, so the best match is the first row and Enter
 * opens it.
 */
function arrangeGroups(items: Item[], search: string): Array<[string, Item[]]> {
  const query = search.trim();
  const byGroup = new Map<string, Array<{ item: Item; score: number }>>();
  for (const item of items) {
    const score = query ? scoreItem(item, query) : 1;
    if (score < (item.group === 'Projects' ? PROJECT_MIN_SCORE : MIN_SCORE)) continue;
    const list = byGroup.get(item.group) ?? [];
    list.push({ item, score });
    byGroup.set(item.group, list);
  }
  const groups = [...byGroup.entries()].map(([heading, list]) => {
    // Array.prototype.sort is stable, so equal scores keep the built order.
    if (query) list.sort((a, b) => b.score - a.score);
    return { heading, list, best: list[0]?.score ?? 0 };
  });
  groups.sort(
    (a, b) => (query ? b.best - a.best : 0) || groupRank(a.heading) - groupRank(b.heading),
  );
  return groups.map(({ heading, list }) => [heading, list.map((x) => x.item)]);
}

const EXPORT_LABELS: Record<ExportFormat, string> = {
  xlsx: 'Export to Excel',
  csv: 'Export to CSV',
  pdf: 'Export marked-up PDF',
};

async function runExport(projectId: string, format: ExportFormat) {
  const id = `palette-export-${format}`;
  toast({ id, title: 'Preparing export…', duration: Infinity });
  try {
    const filename = await downloadExport(projectId, format);
    toast.success('Takeoff exported', filename, { id });
  } catch (error) {
    toast.error('Couldn’t export the takeoff', isApiError(error) ? error.detail : undefined, {
      id,
    });
  }
}

/** After navigating to the Sheets tab, open its file picker (needs the click's user activation). */
function clickUploadInput() {
  const started = Date.now();
  const tick = () => {
    const input = document.querySelector<HTMLInputElement>(
      'main input[type=file][data-upload="drawings"], main input[type=file][accept*=".pdf"]',
    );
    if (input) input.click();
    else if (Date.now() - started < 3000) window.setTimeout(tick, 60);
  };
  window.setTimeout(tick, 0);
}

interface Item extends PaletteCommand {
  group: string;
}

/**
 * A recent project or sheet still there: its project is in the loaded projects list, and a
 * sheet of the open project is among its sheets (deleted elsewhere, or with its drawing set).
 * Unknown while the lists load: kept.
 */
function recentStillExists(
  item: RecentItem,
  projects: readonly ProjectOut[] | undefined,
  openProjectId: string | undefined,
  openSheets: readonly SheetOut[] | undefined,
): boolean {
  if (projects && !projects.some((p) => p.id === item.projectId)) return false;
  if (item.kind === 'sheet' && openSheets && item.projectId === openProjectId) {
    return openSheets.some((s) => s.id === item.id);
  }
  return true;
}

export function PaletteBody({ onNewProject }: { onNewProject: () => void }) {
  const navigate = useNavigate();
  const { projectId, sheetId, inViewer } = useRouteContext();
  const auth = useAuth();
  const canEdit = auth ? auth.canEdit : true;
  const projects = useProjects();
  const sheets = useSheets(projectId);
  const registered = useRegisteredCommands();
  const recent = useRecentItems();
  const [search, setSearch] = useState('');

  const close = () => setCommandPaletteOpen(false);
  const go = (to: string) => {
    close();
    void navigate(to);
  };

  const sheetList: SheetOut[] = useMemo(() => sheets.data ?? [], [sheets.data]);

  const groups = useMemo(() => {
    const out: Item[] = [];
    const overrides = new Map(registered.map((c) => [c.id, c]));

    // ---- Page actions registered by the current page (not overriding a built-in).
    const builtinIds = new Set([
      'new-project',
      'upload-drawings',
      'export-xlsx',
      'export-csv',
      'export-pdf',
      'review-queue',
      'approve-takeoff',
      'keyboard-shortcuts',
    ]);
    for (const c of registered) {
      if (!builtinIds.has(c.id)) out.push({ ...c, group: c.group ?? 'Actions' });
    }

    const builtin = (c: Item) => {
      const o = overrides.get(c.id);
      out.push(o ? { ...c, ...o, group: o.group ?? c.group } : c);
    };

    // ---- Project context
    if (projectId) {
      const toReview = sheetList.filter(needsReview);
      if (canEdit) {
        builtin({
          id: 'upload-drawings',
          label: 'Add drawings',
          group: 'Actions',
          icon: <Upload />,
          keywords: ['upload', 'pdf', 'dwg', 'dxf', 'drawing set'],
          run: () => {
            go(`/projects/${projectId}/sheets`);
            clickUploadInput();
          },
        });
      }
      builtin({
        id: 'review-queue',
        label: toReview.length > 0 ? 'Review next sheet' : 'Review next sheet (all reviewed)',
        hint:
          toReview.length > 0
            ? `${toReview.length} ${toReview.length === 1 ? 'sheet' : 'sheets'} to review`
            : undefined,
        group: 'Actions',
        icon: <ListChecks />,
        keywords: ['needs review', 'review queue', 'next', 'check'],
        disabled: toReview.length === 0,
        run: () => {
          const first = toReview[0];
          if (first) go(`/projects/${projectId}/sheets/${first.id}?review=1`);
        },
      });
      // The decision before the exports. Off the Takeoff tab this opens the tab at the approval;
      // on it, the approval panel's own command opens its dialog (and, once approved, offers
      // "Withdraw approval…" instead).
      const approval = projects.data?.find((p) => p.id === projectId)?.approval;
      if (canEdit && (!approval?.approved || approval.stale)) {
        builtin({
          id: 'approve-takeoff',
          label: approval?.approved ? 'Re-approve takeoff…' : 'Approve takeoff…',
          group: 'Actions',
          icon: <CheckCircle2 />,
          keywords: APPROVE_KEYWORDS,
          run: () => go(`/projects/${projectId}/takeoff#takeoff-approval`),
        });
      }
      (['xlsx', 'csv', 'pdf'] as const).forEach((format) =>
        builtin({
          id: `export-${format}`,
          label: EXPORT_LABELS[format],
          group: 'Actions',
          icon: format === 'pdf' ? <FileDown /> : <FileSpreadsheet />,
          keywords: ['download', 'export', format, 'takeoff'],
          run: () => {
            close();
            void runExport(projectId, format);
          },
        }),
      );

      const tabs: Array<[string, string, ReactNode]> = [
        ['sheets', 'Sheets', <LayoutGrid key="i" />],
        ['takeoff', 'Takeoff', <Table2 key="i" />],
        ['compare', 'Compare', <Scale key="i" />],
        ['activity', 'Activity', <Activity key="i" />],
        ['settings', 'Settings', <Settings2 key="i" />],
      ];
      for (const [path, label, icon] of tabs) {
        out.push({
          id: `tab-${path}`,
          label: `Go to ${label}`,
          group: 'Go to',
          icon,
          keywords: [label.toLowerCase(), 'tab'],
          run: () => go(`/projects/${projectId}/${path}`),
        });
      }
      if (canEdit) {
        out.push({
          id: 'excel-template',
          label: 'Excel template',
          hint: 'Settings',
          group: 'Go to',
          icon: <FileSpreadsheet />,
          keywords: ['template', 'excel', 'workbook', 'columns', 'export format'],
          run: () => go(`/projects/${projectId}/settings#settings-template`),
        });
      }

      // Sheets of this project: only while searching, so the start view stays short.
      if (search.trim()) {
        for (const sheet of sheetList) {
          if (sheet.id === sheetId) continue;
          out.push({
            id: `sheet-${sheet.id}`,
            label: sheetLabel(sheet),
            hint: sheet.title ? displayTitle(sheet.title) : undefined,
            group: 'Sheets',
            icon: <FileText />,
            keywords: [sheet.title ?? '', sheet.discipline, 'sheet'],
            run: () => go(`/projects/${projectId}/sheets/${sheet.id}`),
          });
        }
      }
    }

    // ---- Projects: the 5 most recently updated, or all of them while searching.
    const allProjects = [...(projects.data ?? [])].sort((a, b) =>
      b.updated_at.localeCompare(a.updated_at),
    );
    for (const p of search.trim() ? allProjects : allProjects.slice(0, 5)) {
      if (p.id === projectId && !inViewer) continue;
      out.push({
        id: `project-${p.id}`,
        label: p.name,
        hint: p.client ?? undefined,
        group: 'Projects',
        icon: <FolderOpen />,
        keywords: [p.client ?? '', 'project'],
        run: () => go(`/projects/${p.id}`),
      });
    }

    // ---- General
    if (canEdit) {
      builtin({
        id: 'new-project',
        label: 'New project',
        group: 'General',
        icon: <Plus />,
        keywords: ['create', 'add', 'job'],
        run: () => {
          close();
          onNewProject();
        },
      });
    }
    out.push({
      id: 'all-projects',
      label: 'All projects',
      group: 'General',
      icon: <LayoutGrid />,
      keywords: ['home', 'list'],
      run: () => go('/'),
    });
    if (auth?.isAdmin) {
      out.push({
        id: 'manage-users',
        label: 'Manage users',
        group: 'General',
        icon: <Users />,
        keywords: ['user', 'users', 'people', 'accounts', 'team', 'admin', 'roles', 'invite'],
        run: () => go('/admin/users'),
      });
      out.push({
        id: 'add-user',
        label: 'Add user…',
        group: 'General',
        icon: <UserPlus />,
        keywords: ['add user', 'invite', 'new account', 'team'],
        run: () => go('/admin/users?add=1'),
      });
    }
    builtin({
      id: 'keyboard-shortcuts',
      label: 'Keyboard shortcuts',
      group: 'General',
      icon: <Keyboard />,
      shortcut: '?',
      keywords: ['keys', 'hotkeys', 'help'],
      run: () => {
        close();
        if (inViewer) {
          // The viewer has its own shortcut sheet bound to "?".
          window.setTimeout(() =>
            window.dispatchEvent(new KeyboardEvent('keydown', { key: '?', shiftKey: true })),
          );
        } else {
          openShortcutsDialog();
        }
      },
    });

    return arrangeGroups(out, search);
    // `go` and `close` are stable enough for a palette that rebuilds on open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    registered,
    projectId,
    sheetId,
    sheetList,
    projects.data,
    search,
    canEdit,
    auth?.isAdmin,
    inViewer,
  ]);

  const recentItems = search.trim()
    ? []
    : recent
        .filter((r) => recentStillExists(r, projects.data, projectId, sheets.data))
        .filter((r) => !(r.kind === 'project' && r.id === projectId && !inViewer))
        .filter((r) => !(r.kind === 'sheet' && r.id === sheetId))
        .slice(0, 4);

  // cmdk only auto-selects on search changes; select the first row once the lists load.
  const firstValue = recentItems[0]
    ? itemValue({
        id: `recent-${recentItems[0].kind}-${recentItems[0].id}`,
        label: recentItems[0].label,
        hint: recentItems[0].hint,
      })
    : groups[0]?.[1][0]
      ? itemValue(groups[0][1][0])
      : '';
  const [selected, setSelected] = useState('');
  useEffect(() => {
    if (!search && firstValue && !selected) setSelected(firstValue);
  }, [search, firstValue, selected]);

  return (
    <Command
      label="Command palette"
      loop
      // React owns filtering and order (arrangeGroups): cmdk 1.1 can't put a better-matching
      // group first, so its own filter would let a weak "Actions" match win Enter.
      shouldFilter={false}
      value={selected}
      onValueChange={setSelected}
      className="flex flex-col"
    >
      <div className="flex items-center gap-2.5 border-b border-line px-4">
        <Search className="size-4 shrink-0 text-ink-subtle" aria-hidden="true" />
        <Command.Input
          value={search}
          onValueChange={setSearch}
          // The body loads after the dialog opens, so focus the field once it mounts.
          autoFocus
          placeholder={
            projectId ? 'Search sheets, projects and actions…' : 'Search projects and actions…'
          }
          className="h-12 min-w-0 flex-1 bg-transparent text-base text-ink outline-none placeholder:text-ink-faint"
        />
        <Kbd decorative>Esc</Kbd>
      </div>
      <Command.List className="max-h-[min(420px,60dvh)] scroll-py-2 overflow-y-auto overscroll-contain p-2">
        {search.trim() && groups.length === 0 ? (
          // Not Command.Empty: without cmdk's filter it counts every item, so it never shows.
          <div
            cmdk-empty=""
            role="presentation"
            className="px-3 py-10 text-center text-sm text-ink-muted"
          >
            No results for “{search.trim()}”.
          </div>
        ) : null}
        {recentItems.length > 0 ? (
          <Group heading="Recent">
            {recentItems.map((r) => (
              <PaletteItem
                key={`recent-${r.kind}-${r.id}`}
                item={{
                  id: `recent-${r.kind}-${r.id}`,
                  label: r.label,
                  hint: r.hint,
                  group: 'Recent',
                  icon: r.kind === 'sheet' ? <FileText /> : <Clock3 />,
                  run: () => go(r.href),
                }}
              />
            ))}
          </Group>
        ) : null}
        {groups.map(([heading, items]) => (
          <Group key={heading} heading={heading}>
            {items.map((item) => (
              <PaletteItem key={item.id} item={item} />
            ))}
          </Group>
        ))}
      </Command.List>
      <div className="flex items-center gap-4 border-t border-line bg-subtle px-4 py-2 text-xs text-ink-subtle">
        <span className="flex items-center gap-1.5">
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd>
          to move
        </span>
        <span className="flex items-center gap-1.5">
          <Kbd>Enter</Kbd>
          to open
        </span>
        <span className="ml-auto flex items-center gap-1.5">
          <Kbd combo="mod+k" />
          to close
        </span>
      </div>
    </Command>
  );
}

function Group({ heading, children }: { heading: string; children: ReactNode }) {
  return (
    <Command.Group
      heading={heading}
      className="[&:not(:first-child)]:mt-1 [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-ink-subtle"
    >
      {children}
    </Command.Group>
  );
}

function PaletteItem({ item }: { item: PaletteCommand }) {
  return (
    <Command.Item
      value={itemValue(item)}
      disabled={item.disabled}
      onSelect={() => {
        // Close first, so a command that opens a dialog or navigates starts from a clean slate.
        setCommandPaletteOpen(false);
        item.run();
      }}
      className={cn(
        'group/item relative flex h-9 cursor-default select-none items-center gap-2.5 rounded px-2 text-sm text-ink outline-none',
        'data-[selected=true]:bg-muted data-[disabled=true]:pointer-events-none data-[disabled=true]:opacity-50',
      )}
    >
      <span className="flex shrink-0 text-ink-subtle [&_svg]:size-4" aria-hidden="true">
        {item.icon ?? <ArrowRight />}
      </span>
      <span className="truncate">{item.label}</span>
      {item.hint ? <span className="min-w-0 truncate text-ink-subtle">{item.hint}</span> : null}
      <span className="ml-auto flex shrink-0 items-center gap-2 pl-3">
        {item.shortcut ? <Kbd combo={item.shortcut} decorative /> : null}
        <CornerDownLeft
          className="size-3.5 text-ink-subtle opacity-0 group-data-[selected=true]/item:opacity-100"
          aria-hidden="true"
        />
      </span>
    </Command.Item>
  );
}
