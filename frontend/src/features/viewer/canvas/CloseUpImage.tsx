/**
 * The sharp close-up drawn over the sheet image once the zoom passes the image's own
 * resolution (`lib/closeUp.ts`). Asked for when the view settles; the previous close-up stays
 * until the new one has loaded, and a failed one simply leaves the sheet image showing.
 */
import { useEffect, useRef, useState } from 'react';

import { resolveApiUrl } from '@/api/client';
import type { SheetOut } from '@/api/types';

import { closeUpFor, closeUpPath, closeUpRect, type CloseUp } from '../lib/closeUp';
import { useViewerServices } from '../state/context';

/** Wait this long after the view settles before asking (a pan or zoom often continues). */
const SETTLE_MS = 150;

interface Shot {
  src: string;
  closeUp: CloseUp;
}

export function CloseUpImage({ sheet, opacity }: { sheet: SheetOut; opacity: number }) {
  const { controller } = useViewerServices();
  const [shown, setShown] = useState<Shot | null>(null);
  const [loading, setLoading] = useState<Shot | null>(null);
  const wanted = useRef<string | null>(null);
  const { id, width, height } = sheet;
  const imageDpi = sheet.image_dpi;

  useEffect(() => {
    setShown(null);
    setLoading(null);
    wanted.current = null;
    let timer = 0;
    const update = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        const visible = controller.committedRect;
        if (!visible) return;
        const dpr = typeof window.devicePixelRatio === 'number' ? window.devicePixelRatio : 1;
        const closeUp = closeUpFor(visible, controller.viewport.scale, dpr, {
          width,
          height,
          image_dpi: imageDpi,
        });
        if (!closeUp) {
          wanted.current = null;
          setShown(null);
          setLoading(null);
          return;
        }
        const src = resolveApiUrl(closeUpPath(id, closeUp));
        if (src === wanted.current) return;
        wanted.current = src;
        setLoading({ src, closeUp });
      }, SETTLE_MS);
    };
    update();
    const off = controller.subscribeCommit(update);
    return () => {
      off();
      window.clearTimeout(timer);
    };
  }, [controller, id, width, height, imageDpi]);

  const place = (shot: Shot) => {
    const r = closeUpRect(shot.closeUp);
    return { x: r.x, y: r.y, width: r.w, height: r.h };
  };

  return (
    <>
      {shown ? (
        <image
          data-testid="sheet-close-up"
          href={shown.src}
          {...place(shown)}
          preserveAspectRatio="none"
          opacity={opacity}
          pointerEvents="none"
        />
      ) : null}
      {loading && loading.src !== shown?.src ? (
        <image
          key={loading.src}
          href={loading.src}
          {...place(loading)}
          preserveAspectRatio="none"
          opacity={0}
          pointerEvents="none"
          onLoad={() => {
            if (wanted.current !== loading.src) return;
            setShown(loading);
            setLoading(null);
          }}
          onError={() => {
            if (wanted.current === loading.src) setLoading(null);
          }}
        />
      ) : null}
    </>
  );
}
