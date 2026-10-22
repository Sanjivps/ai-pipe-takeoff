/**
 * Supporting panels of the Compare tab: the manual-takeoff lines that were not compared (with
 * the reason), the proposed acceptance checklist measured on this project, and the
 * estimator's correction effort.
 */
import { ChevronRight, SlidersHorizontal } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';

import { Badge, Button, Table, TBody, TD, TH, THead, TR } from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatInteger, formatNumber } from '@/lib/format';

import { Collapse } from '@/components/ui/Collapse';

import { ATTENTION_REASONS, REASON_LABELS } from './compareModel';
import type { AcceptanceCheck, CorrectionEffort, ManualLine } from './types';

function Disclosure({
  title,
  summary,
  defaultOpen = false,
  children,
}: {
  title: string;
  summary?: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  return (
    <section className="rounded-md border border-line bg-surface">
      <h3>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
          className="focus-ring flex w-full flex-wrap items-center gap-x-3 gap-y-1 rounded-md px-4 py-3 text-left transition-colors duration-fast hover:bg-subtle"
        >
          <ChevronRight
            className={cn(
              'size-4 shrink-0 text-ink-subtle transition-transform duration-base ease-out',
              open && 'rotate-90',
            )}
            aria-hidden="true"
          />
          <span className="text-sm font-semibold text-ink">{title}</span>
          {summary ? <span className="num text-sm text-ink-muted">{summary}</span> : null}
        </button>
      </h3>
      <Collapse open={open} id={id}>
        <div className="border-t border-line">{children}</div>
      </Collapse>
    </section>
  );
}

// ------------------------------------------------------------------ not compared

export function NotComparedPanel({ lines }: { lines: ManualLine[] }) {
  if (lines.length === 0) return null;
  const attention = lines.filter((l) => ATTENTION_REASONS.has(l.reason_code ?? '')).length;
  return (
    <Disclosure
      title={`Lines not compared (${formatInteger(lines.length)})`}
      summary={
        attention > 0 ? (
          <Badge tone="warning">{formatInteger(attention)} to check</Badge>
        ) : (
          'Subtotals and out-of-scope lines'
        )
      }
      defaultOpen={attention > 0}
    >
      <Table dense>
        <THead sticky={false}>
          <TR>
            <TH width={160}>Row</TH>
            <TH>As written</TH>
            <TH width={220}>Why</TH>
          </TR>
        </THead>
        <TBody>
          {lines.map((line) => (
            <TR key={`${line.worksheet}-${line.row}`}>
              <TD muted className="num">
                {line.worksheet} · {line.row}
              </TD>
              <TD>{line.text || '—'}</TD>
              <TD>
                <span title={line.reason ?? undefined}>
                  {ATTENTION_REASONS.has(line.reason_code ?? '') ? (
                    <Badge tone="warning">{REASON_LABELS[line.reason_code ?? ''] ?? 'Check'}</Badge>
                  ) : (
                    <span className="text-sm text-ink-muted">
                      {REASON_LABELS[line.reason_code ?? ''] ?? line.reason}
                    </span>
                  )}
                </span>
              </TD>
            </TR>
          ))}
        </TBody>
      </Table>
    </Disclosure>
  );
}

// ------------------------------------------------------------------ acceptance

const RESULT = {
  pass: { label: 'Met', tone: 'success' },
  fail: { label: 'Not met', tone: 'danger' },
  open: { label: 'To confirm', tone: 'neutral' },
} as const;

const result = (passed: boolean | null) =>
  passed === true ? RESULT.pass : passed === false ? RESULT.fail : RESULT.open;

export function AcceptancePanel({
  checks,
  onEditThresholds,
}: {
  checks: AcceptanceCheck[];
  /** Shown as "Edit thresholds" when the user may change them. */
  onEditThresholds?: () => void;
}) {
  if (checks.length === 0) return null;
  const met = checks.filter((c) => c.passed === true).length;
  const failed = checks.filter((c) => c.passed === false).length;
  const open = checks.length - met - failed;
  return (
    <Disclosure
      title="Acceptance checklist"
      summary={`${met} met · ${failed} not met · ${open} to confirm`}
    >
      <Table dense>
        <THead sticky={false}>
          <TR>
            <TH>Criterion</TH>
            <TH>Proposed threshold</TH>
            <TH>This project</TH>
            <TH width={112}>Result</TH>
          </TR>
        </THead>
        <TBody>
          {checks.map((c) => {
            const r = result(c.passed);
            return (
              <TR key={c.id}>
                <TD>
                  <span className="font-medium text-ink">{c.criterion}</span>
                  <span className="mt-0.5 block text-xs text-ink-subtle">{c.method}</span>
                </TD>
                <TD className="text-ink-muted">{c.threshold}</TD>
                <TD className="num">{c.measured}</TD>
                <TD>
                  <Badge tone={r.tone} dot>
                    {r.label}
                  </Badge>
                </TD>
              </TR>
            );
          })}
        </TBody>
      </Table>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-3">
        <p className="text-xs text-ink-subtle">
          Proposed thresholds, to agree with the client after testing on representative drawings.
          The feasibility report explains how each one is measured.
        </p>
        {onEditThresholds ? (
          <Button size="sm" leftIcon={<SlidersHorizontal />} onClick={onEditThresholds}>
            Edit thresholds
          </Button>
        ) : null}
      </div>
    </Disclosure>
  );
}

// ------------------------------------------------------------------ effort

export function CorrectionPanel({ effort }: { effort: CorrectionEffort | null }) {
  if (!effort || effort.sheets.length === 0) return null;
  const minutes = effort.active_minutes;
  return (
    <Disclosure
      title="Correction effort"
      summary={[
        `${formatInteger(effort.additions)} added`,
        `${formatInteger(effort.edits)} edited`,
        effort.deletions !== null ? `${formatInteger(effort.deletions)} deleted` : null,
        `${formatInteger(effort.verified)} verified`,
        minutes ? `about ${formatNumber(minutes, { digits: 0 })} min of review` : null,
      ]
        .filter(Boolean)
        .join(' · ')}
    >
      <Table dense>
        <THead sticky={false}>
          <TR>
            <TH>Sheet</TH>
            <TH numeric>Added</TH>
            <TH numeric>Edited</TH>
            <TH numeric>Deleted</TH>
            <TH numeric>Verified</TH>
            <TH numeric>Minutes</TH>
          </TR>
        </THead>
        <TBody>
          {effort.sheets.map((s) => (
            <TR key={s.sheet_id ?? s.sheet}>
              <TD className="font-medium">{s.sheet}</TD>
              <TD numeric>{s.additions}</TD>
              <TD numeric>{s.edits}</TD>
              <TD numeric>{effort.deletions === null ? '—' : s.deletions}</TD>
              <TD numeric>{s.verified}</TD>
              <TD numeric>
                {s.active_minutes === null ? '—' : formatNumber(s.active_minutes, { digits: 0 })}
              </TD>
            </TR>
          ))}
        </TBody>
      </Table>
      <p className="border-t border-line px-4 py-3 text-xs text-ink-subtle">{effort.note}</p>
    </Disclosure>
  );
}
