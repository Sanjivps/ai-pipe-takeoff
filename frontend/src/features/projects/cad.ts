/**
 * CAD drawings next to PDF sets: what the upload accepts and how a CAD file is labelled.
 *
 * The server reads DXF directly and converts DWG to DXF with its built-in converter (a
 * file it cannot convert gets a plain message saying how to export it); each paper-space
 * layout becomes a sheet, with the exact scale of its viewports.
 */
import type { DocumentOut } from '@/api/types';

/** File picker / dropzone filter: PDF sets and CAD drawings. */
export const DRAWING_ACCEPT = '.pdf,application/pdf,.dxf,.dwg,image/vnd.dxf,image/vnd.dwg';

/** Formats in plain words, for copy ("PDF, DXF or DWG"). */
export const DRAWING_FORMATS = 'PDF, DXF or DWG';

export function isCadDocument(doc: Pick<DocumentOut, 'source_format'>): boolean {
  return doc.source_format === 'dxf' || doc.source_format === 'dwg';
}

/** Tooltip of the CAD badge. */
export function cadHint(doc: Pick<DocumentOut, 'source_format'>): string {
  const from = doc.source_format === 'dwg' ? 'Converted from DWG and read' : 'Read';
  return `${from} straight from the CAD drawing: layers, linework and the exact viewport scale. Each layout is a sheet.`;
}

/**
 * "3 sheets": every page of a PDF and every layout of a CAD file is a sheet (the glossary's
 * unit for a set; the upload's Activity entry says the same).
 */
export function pageCountLabel(doc: Pick<DocumentOut, 'source_format' | 'page_count'>): string {
  const n = doc.page_count;
  return `${n} ${n === 1 ? 'sheet' : 'sheets'}`;
}
