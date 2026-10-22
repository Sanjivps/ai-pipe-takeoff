/**
 * Floating zoom cluster (bottom-right of the canvas): zoom out / level / zoom in, fit, and
 * the "Dim drawing" control that fades the sheet image so overlays stand out.
 */
import { Contrast, Maximize, Minus, Plus } from 'lucide-react';
import { useEffect, useState } from 'react';

import { IconButton, Kbd, Popover, PopoverContent, PopoverTrigger, Tooltip } from '@/components/ui';

import { ZOOM_STEP, zoomPercent } from '../lib/viewport';
import { useViewerServices } from '../state/context';
import { useViewer } from '../state/store';

function useZoomPercent(): number {
  const { controller } = useViewerServices();
  const [percent, setPercent] = useState(() => zoomPercent(controller.viewport));
  useEffect(() => {
    // Sync first: the initial fit may have been applied before this effect subscribed.
    setPercent(zoomPercent(controller.viewport));
    return controller.subscribe(() => setPercent(zoomPercent(controller.viewport)));
  }, [controller]);
  return percent;
}

export function ZoomControls() {
  const { controller, store } = useViewerServices();
  const percent = useZoomPercent();
  const opacity = useViewer((s) => s.imageOpacity);

  return (
    <div
      data-canvas-ui
      // No backdrop blur: it would re-render behind the bar on every pan frame.
      className="absolute bottom-4 right-4 z-10 flex items-center gap-0.5 rounded-md border border-line bg-surface/95 p-1 shadow-popover"
    >
      <IconButton
        label="Zoom out"
        shortcut={<Kbd>-</Kbd>}
        icon={<Minus />}
        size="sm"
        onClick={() => controller.zoomBy(1 / ZOOM_STEP)}
      />
      <Tooltip content="Fit sheet" shortcut={<Kbd>0</Kbd>}>
        <button
          type="button"
          onClick={() => controller.fit()}
          className="focus-ring num h-7 min-w-[52px] rounded px-1.5 text-center text-xs font-medium text-ink-muted transition-colors duration-fast hover:bg-muted hover:text-ink"
          aria-label={`Zoom ${percent}%. Fit sheet`}
        >
          {percent}%
        </button>
      </Tooltip>
      <IconButton
        label="Zoom in"
        shortcut={<Kbd>+</Kbd>}
        icon={<Plus />}
        size="sm"
        onClick={() => controller.zoomBy(ZOOM_STEP)}
      />
      <span aria-hidden="true" className="mx-0.5 h-4 w-px bg-line" />
      <IconButton
        label="Fit sheet"
        shortcut={<Kbd>0</Kbd>}
        icon={<Maximize />}
        size="sm"
        onClick={() => controller.fit()}
      />
      <Popover>
        <PopoverTrigger asChild>
          <IconButton
            label={
              opacity < 1 ? `Drawing dimmed ${Math.round((1 - opacity) * 100)}%` : 'Dim drawing'
            }
            icon={<Contrast />}
            size="sm"
            pressed={opacity < 1}
          />
        </PopoverTrigger>
        <PopoverContent side="top" align="end" className="w-60" aria-label="Dim drawing">
          <label className="flex flex-col gap-2 text-sm">
            <span className="flex items-center justify-between">
              <span className="font-medium text-ink">Dim drawing</span>
              <span className="num text-xs text-ink-subtle">
                {Math.round((1 - opacity) * 100)}%
              </span>
            </span>
            <input
              type="range"
              min={0}
              max={85}
              step={5}
              value={Math.round((1 - opacity) * 100)}
              onChange={(e) => store.set({ imageOpacity: 1 - Number(e.target.value) / 100 })}
              aria-label="Dim drawing"
              className="w-full accent-[rgb(var(--accent))]"
            />
            <span className="text-xs text-ink-subtle">
              Fades the drawing so the takeoff on top of it is easier to check.
            </span>
          </label>
        </PopoverContent>
      </Popover>
    </div>
  );
}
