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
      <DialogContent
        size="lg"
        title="Keyboard shortcuts"
        description="Single-letter keys work whenever you’re not typing in a field."
      >
        <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
          <section>
            <h3 className="mb-2 text-xs font-medium text-ink-subtle">Tools</h3>
            <ul className="flex flex-col gap-2">
              {TOOLS.map((t) => (
                <li key={t.id} className="flex items-center justify-between gap-4 text-sm">
                  <span className="text-ink">{t.name}</span>
                  <Kbd>{t.key.toUpperCase()}</Kbd>
                </li>
              ))}
            </ul>
          </section>
          {SHORTCUT_GROUPS.map((group) => (
            <section key={group.title}>
              <h3 className="mb-2 text-xs font-medium text-ink-subtle">{group.title}</h3>
              <ul className="flex flex-col gap-2">
                {group.items.map((item) => (
                  <li key={item.combo} className="flex items-center justify-between gap-4 text-sm">
                    <span className="text-ink">{item.label}</span>
                    <span className="flex shrink-0 items-center gap-1">
                      {item.combo.split(' / ').map((combo) => (
                        <Kbd key={combo} combo={combo} />
                      ))}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
        <p className="mt-6 border-t border-line pt-4 text-xs text-ink-subtle">
          Scroll with two fingers to pan. Pinch, or hold Ctrl or ⌘ and scroll, to zoom. While
          drawing, hold Shift for 45° lines and Alt to stop snapping to pipe.
        </p>
      </DialogContent>
    </Dialog>
  );
}
