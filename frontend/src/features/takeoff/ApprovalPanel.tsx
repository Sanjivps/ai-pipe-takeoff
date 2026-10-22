/**
 * Takeoff approval: who signed off the quantities and when, and whether anything changed
 * since. "Approve takeoff" records the approval (with an optional note); a takeoff whose
 * quantities changed after approval says so and asks to re-approve.
 */
import { AlertTriangle, BadgeCheck, ShieldAlert, ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { errorMessage } from '@/api/queryClient';
import type { ApprovalInfo } from '@/api/types';
import { Button, ConfirmDialog, Field, Textarea, toast } from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { cn } from '@/lib/cn';
import { formatDateTime } from '@/lib/format';

import { useApproveTakeoff, useWithdrawApproval } from '@/features/history/api';

import { approvalHeadline, openReviewWarnings } from './traceModel';

function approvedByText(approval: ApprovalInfo): string {
  const who = approval.approved_by ?? 'Unknown user';
  return approval.approved_at ? `${who} on ${formatDateTime(approval.approved_at)}` : who;
}

export interface ApprovalPanelProps {
  projectId: string;
  approval: ApprovalInfo | null;
  /** Current takeoff warnings (open review work is shown before approving). */
  warnings: readonly string[];
}

export function ApprovalPanel({ projectId, approval, warnings }: ApprovalPanelProps) {
  const [confirming, setConfirming] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [note, setNote] = useState('');
  const approve = useApproveTakeoff(projectId);
  const withdraw = useWithdrawApproval(projectId);
  // Admins and estimators approve; a view-only account sees the approval only.
  const canApprove = useCanEdit();
  const open = openReviewWarnings(warnings);
  const approved = Boolean(approval?.approved);
  const stale = approved && Boolean(approval?.stale);

  const submit = async () => {
    const result = await approve.mutateAsync({ note: note.trim() || null });
    setNote('');
    if (result.warnings.length > 0) {
      toast.warning('Takeoff approved with open review work', result.warnings.join(' '));
    } else {
      toast.success('Takeoff approved');
    }
  };

  const tone = !approved ? 'neutral' : stale ? 'warning' : 'success';
  const Icon = !approved ? ShieldCheck : stale ? ShieldAlert : BadgeCheck;

  return (
    <section
      aria-labelledby="takeoff-approval"
      className={cn(
        'flex flex-wrap items-center gap-x-4 gap-y-3 rounded-md border px-4 py-3',
        tone === 'neutral' && 'border-line bg-surface',
        tone === 'success' && 'border-success/30 bg-success-subtle',
        tone === 'warning' && 'border-warning/30 bg-warning-subtle',
      )}
    >
      <Icon
        className={cn(
          'size-5 shrink-0',
          tone === 'neutral' && 'text-ink-subtle',
          tone === 'success' && 'text-success',
          tone === 'warning' && 'text-warning',
        )}
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">
        <h3 id="takeoff-approval" className="text-sm font-semibold text-ink">
          {approvalHeadline(approval)}
        </h3>
        <p className="text-sm text-ink-muted">
          {!approved ? (
            canApprove ? (
              'When the quantities are checked, approve the takeoff to record who signed off and when.'
            ) : (
              'An estimator or an admin approves the takeoff once the quantities are checked.'
            )
          ) : stale ? (
            <>
              Approved by {approvedByText(approval!)}. The quantities have changed since.{' '}
              <Link
                to={`/projects/${projectId}/activity`}
                className="focus-ring rounded-sm font-medium text-accent-fg underline-offset-2 hover:underline print:hidden"
              >
                See what changed
              </Link>
            </>
          ) : (
            <>Approved by {approvedByText(approval!)}.</>
          )}
        </p>
        {approved && approval?.note ? (
          <p className="mt-1 whitespace-pre-line text-sm text-ink">“{approval.note}”</p>
        ) : null}
      </div>
      {canApprove ? (
        <div className="flex items-center gap-2 print:hidden">
          {approved ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                withdraw.reset();
                setWithdrawing(true);
              }}
            >
              Withdraw approval
            </Button>
          ) : null}
          {!approved || stale ? (
            <Button
              variant="primary"
              onClick={() => {
                approve.reset();
                // Re-approving keeps the approval's note unless the estimator changes it.
                setNote(stale ? (approval?.note ?? '') : '');
                setConfirming(true);
              }}
            >
              {stale ? 'Re-approve takeoff' : 'Approve takeoff'}
            </Button>
          ) : null}
        </div>
      ) : null}

      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={stale ? 'Re-approve the takeoff' : 'Approve the takeoff'}
        description="The approval records your name, the time and the current quantities. Any later change to the quantities marks it as changed."
        confirmLabel={stale ? 'Re-approve takeoff' : 'Approve takeoff'}
        onConfirm={submit}
      >
        {open.length > 0 ? (
          <div
            role="alert"
            className="mb-4 flex items-start gap-2 rounded-md border border-warning/30 bg-warning-subtle px-3 py-2 text-sm text-warning-fg"
          >
            <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <div>
              <p className="font-medium">Review work is still open</p>
              <ul className="mt-1 flex list-disc flex-col gap-0.5 pl-4">
                {open.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
              <p className="mt-1">You can approve anyway; the approval notes it.</p>
            </div>
          </div>
        ) : null}
        {approve.error ? <DialogError error={approve.error} /> : null}
        <Field label="Note" hint="Optional, e.g. which set or addendum this covers.">
          <Textarea
            value={note}
            maxLength={2000}
            rows={3}
            onChange={(e) => setNote(e.target.value)}
          />
        </Field>
      </ConfirmDialog>

      <ConfirmDialog
        open={withdrawing}
        onOpenChange={setWithdrawing}
        title="Withdraw the approval?"
        description="The takeoff goes back to not approved. The approval stays in the activity log."
        confirmLabel="Withdraw approval"
        tone="danger"
        onConfirm={async () => {
          await withdraw.mutateAsync();
          toast.success('Approval withdrawn');
        }}
      >
        {withdraw.error ? <DialogError error={withdraw.error} /> : null}
      </ConfirmDialog>
    </section>
  );
}

function DialogError({ error }: { error: unknown }) {
  return (
    <p
      role="alert"
      className="mb-4 rounded-md border border-danger/30 bg-danger-subtle px-3 py-2 text-sm text-danger-fg"
    >
      {errorMessage(error)}
    </p>
  );
}
