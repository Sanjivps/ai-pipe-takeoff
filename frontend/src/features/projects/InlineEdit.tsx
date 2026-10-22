import { Pencil, Plus } from 'lucide-react';
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';

import { Button, IconButton, Input, Spinner } from '@/components/ui';
import { cn } from '@/lib/cn';

export interface InlineEditProps {
  value: string;
  /** Called with the trimmed new value. A rejected promise reverts the edit. */
  onSave: (next: string) => Promise<unknown> | void;
  /** Accessible name of the text box, e.g. "Project name". */
  label: string;
  /** Name of the pencil button, e.g. "Rename project". */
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

  return (
    <div className={cn('group/inline flex min-w-0 items-center gap-0.5', className)}>
      {renderValue(shown)}
      {pending !== null ? <Spinner size="xs" label="Saving" className="text-ink-subtle" /> : null}
      <IconButton
        ref={editButtonRef}
        label={editLabel}
        icon={<Pencil />}
        size="sm"
        onClick={begin}
        tooltip={editLabel}
        className="size-6 text-ink-subtle opacity-0 transition-opacity duration-fast hover:text-ink focus-visible:opacity-100 group-hover/inline:opacity-100 [@media(hover:none)]:opacity-100 print:hidden"
      />
    </div>
  );
}
