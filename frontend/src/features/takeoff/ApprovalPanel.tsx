/**
 * Takeoff approval: the top row of the takeoff summary. Says whether the takeoff is approved,
 * by whom and when, and whether the quantities changed since; "Approve takeoff" records the
 * approval (with an optional note) after summarizing any open review work.
 */
import { RotateCcw } from 'lucide-react';
import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { errorMessage } from '@/api/queryClient';
import type { ApprovalInfo } from '@/api/types';
import { APPROVE_KEYWORDS, useRegisterCommands } from '@/components/layout';
import {
  Button,
  Callout,
  ConfirmDialog,
  Field,
  StatusBadge,
  Textarea,
  toast,
} from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { formatDateTime } from '@/lib/format';

import { useApproveTakeoff, useWithdrawApproval } from '@/features/history/api';

import { openReviewSummary, plainWarning } from './takeoffModel';
import { approvalHeadline } from './traceModel';

const LINK = 'focus-ring rounded-sm font-medium text-accent-fg underline-offset-2 hover:underline';

function approvedByText(approval: ApprovalInfo): string {
  // No account behind the approval (before sign-in was on): the History tab's wording.
  const named = approval.approved_by?.trim();
  const who = named && named !== 'Unknown user' ? named : 'someone (before sign-in)';
  return approval.approved_at ? `${who} on ${formatDateTime(approval.approved_at)}` : who;
}

export interface ApprovalPanelProps {
  projectId: string;
  approval: ApprovalInfo | null;
  /** Current takeoff warnings (open review work is summarized before approving). */
  warnings: readonly string[];
  /** The takeoff shown is filtered, so it may differ from the one the approval covers. */
  filtered?: boolean;
}

export function ApprovalPanel({
  projectId,
  approval,
  warnings,
  filtered = false,
}: ApprovalPanelProps) {
  const [confirming, setConfirming] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [note, setNote] = useState('');
  const approve = useApproveTakeoff(projectId);
  const withdraw = useWithdrawApproval(projectId);
  // Admins and estimators approve; a view-only account sees the approval only.
  const canApprove = useCanEdit();
  const openWork = openReviewSummary(warnings);
  const approved = Boolean(approval?.approved);
  const stale = approved && Boolean(approval?.stale);
  const headline = approvalHeadline(approval, openWork);
  // Approved while items or sheets still need review: amber, and the sentence says what's open.
  const reviewOpen = approved && !stale && Boolean(openWork);
  // Approving or withdrawing swaps the button that opened the dialog for another one, so focus
  // goes to the approval heading (its badge reads the new state) instead of falling to <body>.
  const headingRef = useRef<HTMLHeadingElement>(null);
  const saved = useRef(false);
  const focusHeadingAfterSave = (event: Event) => {
    if (!saved.current) return;
    saved.current = false;
    event.preventDefault();
    headingRef.current?.focus({ preventScroll: true });
  };

  const openApprove = () => {
    approve.reset();
    // Re-approving keeps the approval's note unless the estimator changes it.
    setNote(stale ? (approval?.note ?? '') : '');
    setConfirming(true);
  };
  // ⌘K: "Approve takeoff…" opens this dialog (overrides the palette's go-to-the-tab built-in).
  const approveLabel = stale ? 'Re-approve takeoff…' : 'Approve takeoff…';
  useRegisterCommands(
    !canApprove
      ? []
      : [
          ...(!approved || stale
            ? [
                {
                  id: 'approve-takeoff',
                  label: approveLabel,
                  keywords: APPROVE_KEYWORDS,
                  run: openApprove,
                },
              ]
            : []),
          ...(approved
            ? [
                {
                  id: 'withdraw-approval',
                  label: 'Withdraw approval…',
                  icon: <RotateCcw />,
                  keywords: ['withdraw', 'approval', 'unapprove', 'reopen', 'takeoff'],
                  run: () => {
                    withdraw.reset();
                    setWithdrawing(true);
                  },
                },
              ]
            : []),
        ],
    [canApprove, approved, stale, approval?.note],
  );

  const submit = async () => {
    const result = await approve.mutateAsync({ note: note.trim() || null });
    saved.current = true;
    setNote('');
    if (result.warnings.length > 0) {
      toast.warning(
        'Takeoff approved with open review work',
        result.warnings.map(plainWarning).join(' '),
      );
    } else {
      toast.success('Takeoff approved');
    }
  };

  return (
    <section
      aria-labelledby="takeoff-approval"
      className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3"
    >
      <h3
        id="takeoff-approval"
        ref={headingRef}
        tabIndex={-1}
        className="focus-ring shrink-0 rounded-sm outline-none"
      >
        <StatusBadge
          size="md"
          status={
            !approved ? 'not_started' : stale ? 'changed' : reviewOpen ? 'needs_review' : 'approved'
          }
        >
          {headline}
        </StatusBadge>
      </h3>
      <div className="min-w-0 flex-1 text-sm text-ink-muted">
        <p>
          {!approved ? (
            canApprove ? (
              'Approve once the quantities are checked. The approval records who approved it and when.'
            ) : (
              'An estimator or an admin approves the takeoff once the quantities are checked.'
            )
          ) : stale ? (
            <>
              Approved by {approvedByText(approval!)}. The quantities have changed since.{' '}
              <Link to={`/projects/${projectId}/activity`} className={`${LINK} print:hidden`}>
                See what changed
              </Link>
            </>
          ) : (
            <>
              Approved by {approvedByText(approval!)}
              {reviewOpen ? `, with ${openWork} still open` : ''}.
            </>
          )}
          {approved && approval?.note ? (
            <span className="ml-1 text-ink">“{approval.note}”</span>
          ) : null}
        </p>
        {approved && filtered ? (
          <p className="text-xs text-ink-subtle">
            Filters are on: the approval covers the full takeoff, not this view.
          </p>
        ) : null}
      </div>
      {canApprove ? (
        <div className="flex shrink-0 items-center gap-2 print:hidden">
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
            <Button variant="primary" onClick={openApprove}>
              {stale ? 'Re-approve takeoff' : 'Approve takeoff'}
            </Button>
          ) : null}
        </div>
      ) : null}

      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={stale ? 'Re-approve the takeoff' : 'Approve the takeoff'}
        description="The approval records your name, the time and the current quantities. A later change to the quantities marks the takeoff as changed."
        confirmLabel={stale ? 'Re-approve takeoff' : 'Approve takeoff'}
        onConfirm={submit}
        onCloseAutoFocus={focusHeadingAfterSave}
      >
        {openWork ? (
          <div role="alert" className="mb-4">
            <Callout tone="warning" title="Review isn’t finished">
              {openWork[0]!.toUpperCase() + openWork.slice(1)} are still open. You can approve
              anyway; the approval notes it.
            </Callout>
          </div>
        ) : null}
        {approve.error ? <DialogError error={approve.error} /> : null}
        <Field label="Note" hint="Optional. For example, which set or addendum this covers.">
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
        description="The takeoff goes back to not approved. The approval stays in the activity history."
        confirmLabel="Withdraw approval"
        tone="danger"
        onConfirm={async () => {
          await withdraw.mutateAsync();
          saved.current = true;
          toast.success('Approval withdrawn');
        }}
        onCloseAutoFocus={focusHeadingAfterSave}
      >
        {withdraw.error ? <DialogError error={withdraw.error} /> : null}
      </ConfirmDialog>
    </section>
  );
}

function DialogError({ error }: { error: unknown }) {
  return (
    <div className="mb-4">
      <Callout tone="danger" title="Couldn’t save the approval">
        {errorMessage(error)}
      </Callout>
    </div>
  );
}
