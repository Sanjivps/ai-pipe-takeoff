/**
 * Vitest setup: jest-dom matchers, DOM cleanup, and the browser APIs jsdom lacks that Radix
 * primitives rely on (ResizeObserver, pointer capture, scrollIntoView, matchMedia).
 */
import '@testing-library/jest-dom/vitest';

import { cleanup, configure } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

import { resetSignInRequired, takeLostChange } from '@/api/auth';
import { clearToasts } from '@/components/ui/toast-store';

// The first render of a lazy route (the viewer) can take over a second on a busy machine
// running the suite in parallel; the default 1 s findBy timeout made such tests flaky.
configure({ asyncUtilTimeout: 4000 });

afterEach(() => {
  cleanup();
  clearToasts();
  resetSignInRequired();
  takeLostChange();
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

// jsdom has no pointer capture (Radix and the viewer call it).
const pointerCaptureStubs = {
  hasPointerCapture: () => false,
  setPointerCapture: () => {},
  releasePointerCapture: () => {},
};
for (const [name, value] of Object.entries(pointerCaptureStubs)) {
  if (!(name in Element.prototype)) {
    Object.defineProperty(Element.prototype, name, { value, writable: true, configurable: true });
  }
}
if (!('scrollIntoView' in Element.prototype)) {
  Object.defineProperty(Element.prototype, 'scrollIntoView', { value: () => {}, writable: true });
}

// jsdom doesn't implement scrolling; React Router's <ScrollRestoration> calls it.
window.scrollTo = () => {};
