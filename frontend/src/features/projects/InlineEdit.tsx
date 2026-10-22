import { Pencil, Plus } from 'lucide-react';
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';

import { Button, Input, Spinner, Tooltip } from '@/components/ui';
import { cn } from '@/lib/cn';

export interface InlineEditProps {
  value: string;
  /** Called with the trimmed new value. A rejected promise reverts the edit. */
  onSave: (next: string) => Promise<unknown> | void;
  /** Accessible name of the text box, e.g. "Project name". */
  label: string;
  /** Name of the button over the value that starts the edit, e.g. "Rename project". */
  editLabel: string;
  /** Renders the value in display mode (e.g. inside an `h1`). */
  renderValue: (value: string) => ReactNode;
  /** When the value is empty, show an "add" button with this text instead (e.g. "Add client"). */
  emptyLabel?: string;
  /** An empty value is not saved (the edit reverts). */
  required?: boolean;
  maxLength?: number;
  /** Show the value only, with no way to edit it (view-only accounts). */
  readOnly?: boolean;
  inputClassName?: string;
  className?: string;
}

/**
 * Text that turns into a text box in place. Enter or leaving the field saves, Escape
 * cancels. While saving, the new text shows with a spinner; on failure it reverts (the
 * mutation's global toast explains why).
 */
export function InlineEdit({
  value,
  onSave,
  label,
  editLabel,
  renderValue,
  emptyLabel,
  required = false,
  maxLength = 200,
  readOnly = false,
  inputClassName,
  className,
}: InlineEditProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [pending, setPending] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const editButtonRef = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);

  useEffect(() => {
    if (editing) inputRef.current?.select();
  }, [editing]);

  useEffect(() => {
    if (!editing && restoreFocus.current) {
      restoreFocus.current = false;
      editButtonRef.current?.focus();
    }
  }, [editing]);

  // Guards against a second finish (blur fired by the input unmounting after Enter/Escape).
  const active = useRef(false);

  const begin = () => {
    setDraft(value);
    active.current = true;
    setEditing(true);
  };

  const finish = (save: boolean, fromKeyboard: boolean) => {
    if (!active.current) return;
    active.current = false;
    restoreFocus.current = fromKeyboard;
    setEditing(false);
    const next = draft.trim();
    if (!save || next === value.trim() || (required && !next)) return;
    const result = onSave(next);
    if (result instanceof Promise) {
      setPending(next);
      result.catch(() => undefined).finally(() => setPending(null));
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      finish(true, true);
    } else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      finish(false, true);
    }
  };

  if (editing) {
    return (
      <div className={cn('flex min-w-0 items-center gap-3', className)}>
        <Input
          ref={inputRef}
          aria-label={label}
          value={draft}
          maxLength={maxLength}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          onBlur={() => finish(true, false)}
          className={inputClassName}
          autoComplete="off"
        />
        <p
          aria-hidden="true"
          className="hidden shrink-0 whitespace-nowrap text-xs font-normal text-ink-subtle duration-fast animate-in fade-in-0 sm:block"
        >
          Enter to save · Esc to cancel
        </p>
      </div>
    );
  }

  const shown = pending ?? value;
  if (readOnly) {
    return shown ? (
      <div className={cn('flex min-w-0 items-center gap-1', className)}>{renderValue(shown)}</div>
    ) : null;
  }
  if (!shown && emptyLabel) {
    return (
      <Button
        ref={editButtonRef}
        variant="ghost"
        size="sm"
        leftIcon={<Plus />}
        onClick={begin}
        className={cn('-ml-2 print:hidden', className)}
      >
        {emptyLabel}
      </Button>
    );
  }

  // The value itself starts the edit: a transparent button laid over it (the text stays a real
  // heading or span), so editable and view-only headers have the same layout and nothing
  // moves on hover. Touch screens, with no hover, also get a small pencil after the text.
  return (
    <div className={cn('group/inline relative flex min-w-0 items-center gap-1.5', className)}>
      {renderValue(shown)}
      <Pencil
        aria-hidden="true"
        className="hidden size-3.5 shrink-0 text-ink-subtle print:hidden [@media(hover:none)]:inline-flex"
      />
      {pending !== null ? <Spinner size="xs" label="Saving" className="text-ink-subtle" /> : null}
      <Tooltip content={editLabel}>
        <button
          ref={editButtonRef}
          type="button"
          aria-label={editLabel}
          onClick={begin}
          className="absolute inset-y-0 -inset-x-1.5 cursor-text rounded-md transition-colors duration-fast hover:bg-ink/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 print:hidden"
        />
      </Tooltip>
    </div>
  );
}
