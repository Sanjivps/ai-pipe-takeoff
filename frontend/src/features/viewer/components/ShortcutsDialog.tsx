import { Dialog, DialogContent, Kbd } from '@/components/ui';

import { useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { SHORTCUT_GROUPS, TOOLS } from '../tools';

/** "?" — every viewer shortcut on one screen. */
export function ShortcutsDialog() {
  const { store } = useViewerServices();
  const open = useViewer((s) => s.helpOpen);
  return (
    <Dialog open={open} onOpenChange={(helpOpen) => store.set({ helpOpen })}>
      <DialogContent size="lg" title="Keyboard shortcuts">
        <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
          <section>
            <h3 className="mb-2 text-sm font-semibold text-ink">Tools</h3>
            <ul className="flex flex-col gap-1.5">
              {TOOLS.map((t) => (
                <li key={t.id} className="flex items-center justify-between gap-4 text-sm">
                  <span className="text-ink-muted">{t.name}</span>
                  <Kbd>{t.key.toUpperCase()}</Kbd>
                </li>
              ))}
            </ul>
          </section>
          {SHORTCUT_GROUPS.map((group) => (
            <section key={group.title}>
              <h3 className="mb-2 text-sm font-semibold text-ink">{group.title}</h3>
              <ul className="flex flex-col gap-1.5">
                {group.items.map((item) => (
                  <li key={item.combo} className="flex items-center justify-between gap-4 text-sm">
                    <span className="text-ink-muted">{item.label}</span>
                    <Kbd combo={item.combo} />
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
        <p className="mt-5 text-xs text-ink-subtle">
          Scroll with two fingers to pan; pinch or hold Ctrl/⌘ and scroll to zoom. While drawing,
          hold Shift for straight 45° lines and Alt to stop snapping.
        </p>
      </DialogContent>
    </Dialog>
  );
}
