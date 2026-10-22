import { useState, type ReactNode } from 'react';

import { Button } from './Button';
import { Dialog, DialogContent } from './Dialog';

export interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  /** Extra content between description and buttons. */
  children?: ReactNode;
  /** Name the action: "Delete project", not "OK". */
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: 'default' | 'danger';
  /**
   * Called on confirm. If it returns a promise, the button shows a spinner and the dialog
   * closes when it resolves (stays open if it rejects, so the user can retry).
   */
  onConfirm: () => void | Promise<unknown>;
  /**
   * Runs when the dialog closes, before focus returns to the opener. Call
   * `event.preventDefault()` and focus something else when the action removed the opener.
   */
  onCloseAutoFocus?: (event: Event) => void;
}

/**
 * Ask before an irreversible action (delete a project, re-analyze and discard edits).
 * Reversible actions don't confirm: do them and offer Undo in a toast. Title "Delete {thing}?",
 * body states the consequence, confirm label is verb + noun ("Delete project").
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  tone = 'default',
  onConfirm,
  onCloseAutoFocus,
}: ConfirmDialogProps) {
  const [pending, setPending] = useState(false);

  const handleConfirm = async () => {
    const result = onConfirm();
    if (!(result instanceof Promise)) {
      onOpenChange(false);
      return;
    }
    setPending(true);
    try {
      await result;
      onOpenChange(false);
    } catch {
      // Keep the dialog open; the error is surfaced by the caller (toast / inline).
    } finally {
      setPending(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => (pending ? undefined : onOpenChange(next))}>
      <DialogContent
        size="sm"
        title={title}
        description={description}
        hideClose
        preventOutsideClose={pending}
        onCloseAutoFocus={onCloseAutoFocus}
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => onOpenChange(false)}
              disabled={pending}
              // A destructive confirm opens with focus on Cancel, so Enter never deletes.
              data-autofocus={tone === 'danger' ? true : undefined}
            >
              {cancelLabel}
            </Button>
            <Button
              variant={tone === 'danger' ? 'danger' : 'primary'}
              loading={pending}
              onClick={handleConfirm}
            >
              {confirmLabel}
            </Button>
          </>
        }
      >
        {children}
      </DialogContent>
    </Dialog>
  );
}
