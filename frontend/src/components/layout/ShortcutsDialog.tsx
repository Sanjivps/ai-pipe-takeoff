import { Dialog, DialogContent } from '@/components/ui/Dialog';
import { Kbd } from '@/components/ui/Kbd';
import { SHORTCUT_GROUPS, TOOLS } from '@/features/viewer/tools';

import { setShortcutsDialogOpen, useShortcutsDialogOpen } from './shortcuts-store';

const APP_SHORTCUTS: ReadonlyArray<{ combo: string; label: string }> = [
  { combo: 'mod+k', label: 'Search projects, sheets and actions' },
  { combo: '/', label: 'Search or filter this page' },
  { combo: '?', label: 'Show keyboard shortcuts' },
  { combo: 'escape', label: 'Close a dialog or menu' },
];

function ShortcutList({
  title,
  items,
}: {
  title: string;
  items: ReadonlyArray<{ combo: string; label: string }>;
}) {
  return (
    <section className="flex flex-col gap-1">
      <h3 className="text-xs font-medium text-ink-subtle">{title}</h3>
      <dl className="flex flex-col">
        {items.map((item) => (
          <div
            key={`${item.combo}-${item.label}`}
            className="flex items-center justify-between gap-4 border-b border-line py-1.5 last:border-b-0"
          >
            <dt className="text-sm text-ink">{item.label}</dt>
            <dd className="flex shrink-0 items-center gap-1">
              {item.combo.split(' / ').map((combo) => (
                <Kbd key={combo} combo={combo} />
              ))}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

/** App-wide shortcut sheet ("?" outside the viewer, or "Keyboard shortcuts" in ⌘K). */
export function ShortcutsDialog() {
  const open = useShortcutsDialogOpen();
  return (
    <Dialog open={open} onOpenChange={setShortcutsDialogOpen}>
      <DialogContent
        title="Keyboard shortcuts"
        description="Shortcuts don’t fire while you’re typing in a field."
        size="lg"
      >
        <div className="grid gap-6 sm:grid-cols-2">
          <ShortcutList title="Everywhere" items={APP_SHORTCUTS} />
          <ShortcutList
            title="Sheet viewer: tools"
            items={TOOLS.map((tool) => ({ combo: tool.key, label: tool.name }))}
          />
          {SHORTCUT_GROUPS.map((group) => (
            <ShortcutList
              key={group.title}
              title={`Sheet viewer: ${group.title.toLowerCase()}`}
              items={group.items}
            />
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}
