/**
 * Data access for sheet notes and the project's specification material rules.
 *
 * Query keys: a sheet's notes live under the sheet prefix (`['sheet', id, 'notes']`) and the
 * rules under the project prefix (`['project', id, 'material-rules']`), so the existing
 * invalidations (finished analysis jobs, refreshed sheets) refresh them too. A rule edit
 * also refreshes the takeoff.
 */
import { skipToken, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { apiFetch } from '@/api/client';
import { queryKeys } from '@/api/hooks';

import type {
  SheetNotesOut,
  SpecMaterialRuleOut,
  SpecMaterialRulesOut,
  SpecRuleUpdate,
} from './types';

const enc = encodeURIComponent;

export const specKeys = {
  sheetNotes: (sheetId: string) => [...queryKeys.sheetDetail(sheetId), 'notes'] as const,
  materialRules: (projectId: string) =>
    [...queryKeys.project(projectId), 'material-rules'] as const,
};

export const getSheetNotes = (sheetId: string, signal?: AbortSignal) =>
  apiFetch<SheetNotesOut>(`/sheets/${enc(sheetId)}/notes`, { signal });

export const getMaterialRules = (projectId: string, signal?: AbortSignal) =>
  apiFetch<SpecMaterialRulesOut>(`/projects/${enc(projectId)}/material-rules`, { signal });

export const updateMaterialRule = (projectId: string, key: string, body: SpecRuleUpdate) =>
  apiFetch<SpecMaterialRuleOut>(`/projects/${enc(projectId)}/material-rules/${enc(key)}`, {
    method: 'PATCH',
    body,
  });

export const resetMaterialRule = (projectId: string, key: string) =>
  apiFetch<SpecMaterialRuleOut | null>(`/projects/${enc(projectId)}/material-rules/${enc(key)}`, {
    method: 'DELETE',
  });

export function useSheetNotes(sheetId: string | null) {
  return useQuery({
    queryKey: specKeys.sheetNotes(sheetId ?? ''),
    queryFn: sheetId ? ({ signal }) => getSheetNotes(sheetId, signal) : skipToken,
    retry: false,
    staleTime: 30_000,
  });
}

export function useMaterialRules(projectId: string) {
  return useQuery({
    queryKey: specKeys.materialRules(projectId),
    queryFn: ({ signal }) => getMaterialRules(projectId, signal),
    retry: false,
  });
}

export function useUpdateMaterialRule(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ key, body }: { key: string; body: SpecRuleUpdate | null }) =>
      body ? updateMaterialRule(projectId, key, body) : resetMaterialRule(projectId, key),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: specKeys.materialRules(projectId) });
      void qc.invalidateQueries({ queryKey: queryKeys.takeoffAll(projectId) });
    },
  });
}
