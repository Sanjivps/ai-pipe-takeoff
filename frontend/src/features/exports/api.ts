/**
 * Export-upgrade API calls and hooks: the client Excel template (upload, describe, map,
 * remove) and the extra downloads (filled template, per-item CSV).
 */
import { skipToken, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';

import { reportSignInRequired } from '@/api/auth';
import {
  ApiError,
  apiFetch,
  apiUrl,
  downloadFile,
  errorDetailFromBody,
  NETWORK_ERROR_DETAIL,
  SIGN_IN_DETAIL,
} from '@/api/client';
import { queryKeys } from '@/api/queryKeys';
import { errorMessage, isAbortError } from '@/api/queryClient';
import type { ExportTemplate, ProjectSettings, TakeoffQuery } from '@/api/types';
import { toast } from '@/components/ui';

import type { ExportTemplateInfo, ExportTemplateSource, ExportTemplateUpdate } from './types';

const enc = encodeURIComponent;

/** Largest template the server accepts. */
export const MAX_TEMPLATE_BYTES = 10 * 1024 * 1024;
export const TEMPLATE_ACCEPT = '.xlsx,.xltx';

export const exportTemplateKey = (projectId: string) =>
  ['project', projectId, 'export-template'] as const;

export const exportTemplateSourcesKey = (projectId: string) =>
  ['project', projectId, 'export-template', 'sources'] as const;

const templatePath = (projectId: string) => `/projects/${enc(projectId)}/export-template`;

// ------------------------------------------------------------------ client

export const getExportTemplate = (projectId: string, signal?: AbortSignal) =>
  apiFetch<ExportTemplateInfo>(templatePath(projectId), { signal });

export const updateExportTemplate = (projectId: string, body: ExportTemplateUpdate) =>
  apiFetch<ExportTemplateInfo>(templatePath(projectId), { method: 'PUT', body });

export const deleteExportTemplate = (projectId: string) =>
  apiFetch<void>(templatePath(projectId), { method: 'DELETE' });

/** Other projects' templates this project can reuse. */
export const getExportTemplateSources = (projectId: string, signal?: AbortSignal) =>
  apiFetch<ExportTemplateSource[]>(`${templatePath(projectId)}/sources`, { signal });

/** Use another project's template file and column mapping. */
export const copyExportTemplate = (projectId: string, sourceProjectId: string) =>
  apiFetch<ExportTemplateInfo>(`${templatePath(projectId)}/copy`, {
    method: 'POST',
    body: { source_project_id: sourceProjectId },
  });

/** Multipart upload (JSON-only `apiFetch` can't send files). Rejects with `ApiError`. */
export async function uploadExportTemplate(
  projectId: string,
  file: File,
): Promise<ExportTemplateInfo> {
  const form = new FormData();
  form.append('file', file, file.name);
  let response: Response;
  try {
    response = await fetch(apiUrl(templatePath(projectId)), {
      method: 'POST',
      body: form,
      headers: { Accept: 'application/json' },
    });
  } catch (error) {
    throw new ApiError(0, NETWORK_ERROR_DETAIL, error);
  }
  const text = await response.text();
  let body: unknown = text;
  try {
    body = text ? JSON.parse(text) : undefined;
  } catch {
    /* keep the text */
  }
  if (!response.ok) {
    if (response.status === 401) {
      reportSignInRequired();
      throw new ApiError(401, SIGN_IN_DETAIL, body);
    }
    throw new ApiError(
      response.status,
      errorDetailFromBody(response.status, body, response.statusText),
      body,
    );
  }
  return body as ExportTemplateInfo;
}

function takeoffParams(opts: TakeoffQuery) {
  return { include_existing: opts.includeExisting, sheet_ids: opts.sheetIds };
}

/** The project's client template filled with the takeoff. */
export const templateExportUrl = (projectId: string, opts: TakeoffQuery = {}) =>
  apiUrl(`/projects/${enc(projectId)}/export.xlsx`, { ...takeoffParams(opts), template: 1 });

/** Every counted drawing item with its sheet and location, as CSV. */
export const itemsCsvUrl = (projectId: string, opts: TakeoffQuery = {}) =>
  apiUrl(`/projects/${enc(projectId)}/export.csv`, { ...takeoffParams(opts), detail: 'items' });

// ------------------------------------------------------------------ hooks

/** The stored template and its mapping; idle until `enabled` (a template is set). */
export function useExportTemplate(projectId: string, enabled: boolean) {
  return useQuery({
    queryKey: exportTemplateKey(projectId),
    queryFn: enabled ? ({ signal }) => getExportTemplate(projectId, signal) : skipToken,
    retry: false,
  });
}

/** Keep the template query and `ProjectSettings.export_template` in step (no refetch flicker). */
function useTemplateCache(projectId: string) {
  const qc = useQueryClient();
  const setSettingsTemplate = (template: ExportTemplate | null) =>
    qc.setQueryData<ProjectSettings>(queryKeys.projectSettings(projectId), (s) =>
      s ? { ...s, export_template: template } : s,
    );
  return {
    set: (info: ExportTemplateInfo) => {
      qc.setQueryData(exportTemplateKey(projectId), info);
      setSettingsTemplate(info.template);
    },
    clear: () => {
      qc.removeQueries({ queryKey: exportTemplateKey(projectId) });
      setSettingsTemplate(null);
    },
  };
}

export function useUploadExportTemplate(projectId: string) {
  const cache = useTemplateCache(projectId);
  return useMutation({
    mutationFn: (file: File) => uploadExportTemplate(projectId, file),
    meta: { errorMessage: 'Couldn’t use this template' },
    onSuccess: cache.set,
  });
}

export function useUpdateExportTemplate(projectId: string) {
  const cache = useTemplateCache(projectId);
  return useMutation({
    mutationFn: (body: ExportTemplateUpdate) => updateExportTemplate(projectId, body),
    meta: { errorMessage: 'Couldn’t change the template mapping' },
    onSuccess: cache.set,
  });
}

/** Other projects with a template on file; idle until `enabled` (no template here yet). */
export function useExportTemplateSources(projectId: string, enabled: boolean) {
  return useQuery({
    queryKey: exportTemplateSourcesKey(projectId),
    queryFn: enabled ? ({ signal }) => getExportTemplateSources(projectId, signal) : skipToken,
    retry: false,
  });
}

export function useCopyExportTemplate(projectId: string) {
  const cache = useTemplateCache(projectId);
  return useMutation({
    mutationFn: (sourceProjectId: string) => copyExportTemplate(projectId, sourceProjectId),
    meta: { errorMessage: 'Couldn’t use that template' },
    onSuccess: cache.set,
  });
}

export function useDeleteExportTemplate(projectId: string) {
  const cache = useTemplateCache(projectId);
  return useMutation({
    mutationFn: () => deleteExportTemplate(projectId),
    meta: { errorMessage: 'Couldn’t remove the template' },
    onSuccess: cache.clear,
  });
}

export type ExtraExport = 'template' | 'items';

const EXTRA_LABELS: Record<ExtraExport, string> = {
  template: 'Excel template',
  items: 'item list',
};

/** "Couldn’t export with the Excel template" / "Couldn’t export the item list". */
const failureTitle = (kind: ExtraExport) =>
  kind === 'template'
    ? `Couldn’t export with the ${EXTRA_LABELS.template}`
    : `Couldn’t export the ${EXTRA_LABELS[kind]}`;

/**
 * Download your filled Excel template or the per-item CSV with the current takeoff filters,
 * one at a time, with a toast naming the saved file or the failure.
 */
export function useExtraExport(projectId: string, query: TakeoffQuery = {}) {
  const [pending, setPending] = useState<ExtraExport | null>(null);
  const { includeExisting, sheetIds } = query;

  const run = useCallback(
    async (kind: ExtraExport) => {
      if (pending) return;
      setPending(kind);
      try {
        const opts = { includeExisting, sheetIds };
        const filename =
          kind === 'template'
            ? await downloadFile(templateExportUrl(projectId, opts), 'takeoff-template.xlsx')
            : await downloadFile(itemsCsvUrl(projectId, opts), 'takeoff-items.csv');
        toast.success('Takeoff exported', filename);
      } catch (error) {
        if (!isAbortError(error)) {
          toast.error(failureTitle(kind), errorMessage(error));
        }
      } finally {
        setPending(null);
      }
    },
    [pending, projectId, includeExisting, sheetIds],
  );

  return { pending, run };
}
