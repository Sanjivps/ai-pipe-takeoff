/**
 * ⌘K / Ctrl+K command palette (DESIGN_SYSTEM.md, Command palette): jump to a project, a sheet
 * ("P1.1") or a project tab, and run common actions (new project, upload drawings, export,
 * open the review queue, keyboard shortcuts). Recent projects and sheets come first.
 *
 * Pages add or override actions with `useRegisterCommands` (command-store.ts). The palette's
 * data hooks only run while it is open.
 */
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { Command, defaultFilter } from 'cmdk';
import {
  ArrowRight,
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
  Users,
  Activity,
  Scale,
  Table2,
  FileDown,
} from 'lucide-react';
import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';

import { downloadExport, isApiError, type ExportFormat } from '@/api/client';
import { useProjects, useSheets } from '@/api/hooks';
import type { SheetOut } from '@/api/types';
import { Kbd } from '@/components/ui/Kbd';
import { overlayMotion } from '@/components/ui/motion-classes';
import { toast } from '@/components/ui/toast-store';
import { useAuth } from '@/features/auth/auth-context';
import { needsReview, sheetLabel } from '@/features/projects/sheetModel';
import { cn } from '@/lib/cn';

import {
  setCommandPaletteOpen,
  useCommandPaletteOpen,
  useRegisteredCommands,
  type PaletteCommand,
} from './command-store';
import { useRecentItems } from './recent-items';
import { useRouteContext } from './route-context';
import { openShortcutsDialog } from './shortcuts-store';

const NewProjectDialog = lazy(() =>
  import('@/features/projects/NewProjectDialog').then((m) => ({ default: m.NewProjectDialog })),
);

const SEP = '\u001f';
/** Search on the label, hint and keywords only, never on ids. */
const filter = (value: string, search: string, keywords?: string[]) =>
  defaultFilter(value.split(SEP)[0] ?? '', search, keywords);

/** cmdk value: searchable text, then the id after a separator (ignored by `filter`). */
function itemValue(item: Pick<PaletteCommand, 'id' | 'label' | 'hint'>): string {
  return `${item.label} ${item.hint ?? ''}`.trim() + SEP + item.id;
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
    toast.success('Export ready', filename, { id });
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

export function CommandPalette() {
  const open = useCommandPaletteOpen();
  const [newProject, setNewProject] = useState(false);
  return (
    <>
      <DialogPrimitive.Root open={open} onOpenChange={setCommandPaletteOpen}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay
            className={cn('fixed inset-0 z-palette bg-scrim/20', overlayMotion)}
          />
          <DialogPrimitive.Content
            aria-describedby={undefined}
            className={cn(
              'fixed inset-x-0 top-[max(16px,14vh)] z-palette mx-auto w-[calc(100vw-32px)] max-w-[640px] overflow-hidden',
              'rounded-lg border border-line bg-surface shadow-dialog focus:outline-none',
              'data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-[0.98] data-[state=open]:duration-base data-[state=open]:ease-out',
              'data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-[0.98] data-[state=closed]:duration-exit-base data-[state=closed]:ease-in',
            )}
          >
            <DialogPrimitive.Title className="sr-only">Command palette</DialogPrimitive.Title>
            {open ? <PaletteBody onNewProject={() => setNewProject(true)} /> : null}
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
      {newProject ? (
        <Suspense fallback={null}>
          <NewProjectDialog open={newProject} onOpenChange={setNewProject} />
        </Suspense>
      ) : null}
    </>
  );
}

interface Item extends PaletteCommand {
  group: string;
}

function PaletteBody({ onNewProject }: { onNewProject: () => void }) {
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
    navigate(to);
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
          label: 'Upload drawings',
          group: 'Actions',
          icon: <Upload />,
          keywords: ['add', 'pdf', 'dwg', 'dxf', 'drawing set'],
          run: () => {
            go(`/projects/${projectId}/sheets`);
            clickUploadInput();
          },
        });
      }
      builtin({
        id: 'review-queue',
        label: toReview.length > 0 ? 'Open review queue' : 'Open review queue (all reviewed)',
        hint:
          toReview.length > 0
            ? `${toReview.length} ${toReview.length === 1 ? 'sheet' : 'sheets'} to review`
            : undefined,
        group: 'Actions',
        icon: <ListChecks />,
        keywords: ['needs review', 'next', 'check'],
        disabled: toReview.length === 0,
        run: () => {
          const first = toReview[0];
          if (first) go(`/projects/${projectId}/sheets/${first.id}?review=1`);
        },
      });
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

      // Sheets of this project: only while searching, so the start view stays short.
      if (search.trim()) {
        for (const sheet of sheetList) {
          if (sheet.id === sheetId) continue;
          out.push({
            id: `sheet-${sheet.id}`,
            label: sheetLabel(sheet),
            hint: sheet.title ?? undefined,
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
        keywords: ['accounts', 'team', 'admin', 'roles'],
        run: () => go('/admin/users'),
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

    const order = ['Actions', 'Go to', 'Sheets', 'Projects', 'General'];
    const rank = (group: string) => (order.includes(group) ? order.indexOf(group) : order.length);
    const byGroup = new Map<string, Item[]>();
    for (const item of out) {
      const list = byGroup.get(item.group) ?? [];
      list.push(item);
      byGroup.set(item.group, list);
    }
    return [...byGroup.entries()].sort(([a], [b]) => rank(a) - rank(b));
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
      filter={filter}
      value={selected}
      onValueChange={setSelected}
      className="flex flex-col"
    >
      <div className="flex items-center gap-2.5 border-b border-line px-4">
        <Search className="size-4 shrink-0 text-ink-subtle" aria-hidden="true" />
        <Command.Input
          value={search}
          onValueChange={setSearch}
          placeholder={
            projectId ? 'Search sheets, projects and actions…' : 'Search projects and actions…'
          }
          className="h-12 min-w-0 flex-1 bg-transparent text-base text-ink outline-none placeholder:text-ink-faint"
        />
        <Kbd>Esc</Kbd>
      </div>
      <Command.List className="max-h-[min(420px,60dvh)] scroll-py-2 overflow-y-auto overscroll-contain p-2">
        <Command.Empty className="px-3 py-10 text-center text-sm text-ink-muted">
          No results for “{search.trim()}”.
        </Command.Empty>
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
      keywords={item.keywords?.filter(Boolean)}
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
        {item.shortcut ? <Kbd combo={item.shortcut} /> : null}
        <CornerDownLeft
          className="size-3.5 text-ink-subtle opacity-0 group-data-[selected=true]/item:opacity-100"
          aria-hidden="true"
        />
      </span>
    </Command.Item>
  );
}
