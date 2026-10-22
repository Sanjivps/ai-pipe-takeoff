import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useAuthStatus } from '@/features/auth/api';
import { uploadBenchmark } from '@/features/compare/api';
import { uploadExportTemplate } from '@/features/exports/api';
import { createWrapper } from '@/test/utils';

import { ApiError, NETWORK_ERROR_DETAIL } from './client';

afterEach(() => {
  vi.unstubAllGlobals();
});

function failFetch() {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))),
  );
}

const file = (name: string) => new File(['x'], name);

/** Every request path says the same thing when the server can't be reached. */
describe('network failure copy', () => {
  it('compare uploads reject with the shared message', async () => {
    failFetch();
    const error = await uploadBenchmark('p1', file('manual.xlsx')).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(0);
    expect((error as ApiError).detail).toBe(NETWORK_ERROR_DETAIL);
  });

  it('export template uploads reject with the shared message', async () => {
    failFetch();
    const error = await uploadExportTemplate('p1', file('template.xlsx')).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).detail).toBe(NETWORK_ERROR_DETAIL);
  });

  it('auth requests reject with the shared message', async () => {
    failFetch();
    const { result } = renderHook(() => useAuthStatus(), { wrapper: createWrapper() });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.error).toBeInstanceOf(ApiError);
    expect((result.current.error as ApiError).detail).toBe(NETWORK_ERROR_DETAIL);
  });

  it('never mentions the backend', () => {
    expect(NETWORK_ERROR_DETAIL).not.toMatch(/backend/i);
  });
});
