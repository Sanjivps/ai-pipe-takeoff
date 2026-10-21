/**
 * Vitest setup: jest-dom matchers, DOM cleanup, and the browser APIs jsdom lacks that Radix
 * primitives rely on (ResizeObserver, pointer capture, scrollIntoView, matchMedia).
 */
import '@testing-library/jest-dom/vitest';

import { cleanup, configure } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

import { resetSignInRequired } from '@/api/auth';
import { clearToasts } from '@/components/ui/toast-store';

// The first render of a lazy route (the viewer) can take over a second on a busy machine
// running the suite in parallel; the default 1 s findBy timeout made such tests flaky.
configure({ asyncUtilTimeout: 4000 });

afterEach(() => {
  cleanup();
  clearToasts();
  resetSignInRequired();
});

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

if (!('ResizeObserver' in globalThis)) {
  vi.stubGlobal('ResizeObserver', ResizeObserverStub);
}

if (!window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

const elementProto = Element.prototype as Element & {
  hasPointerCapture?: (id: number) => boolean;
  setPointerCapture?: (id: number) => void;
  releasePointerCapture?: (id: number) => void;
};
elementProto.hasPointerCapture ??= () => false;
elementProto.setPointerCapture ??= () => {};
elementProto.releasePointerCapture ??= () => {};
if (!('scrollIntoView' in Element.prototype)) {
  Object.defineProperty(Element.prototype, 'scrollIntoView', { value: () => {}, writable: true });
}

// jsdom doesn't implement scrolling; React Router's <ScrollRestoration> calls it.
window.scrollTo = (() => {}) as typeof window.scrollTo;
