import { useEffect, useState, type FormEvent } from 'react';

import { errorMessage } from '@/api/queryClient';
import { Button, Field } from '@/components/ui';

import { useChangePassword } from './api';
import { FormError } from './AuthLayout';
import { PasswordInput } from './PasswordInput';
import { MIN_PASSWORD_LENGTH, passwordError } from './passwordRules';

export interface ChangePasswordFormProps {
  onDone?: () => void;
  /** Label of the first field (e.g. "Temporary password" for a forced change). */
  currentLabel?: string;
  submitLabel?: string;
  /**
   * `card` (the choose-password page): large fields and a full-width button.
   * `dialog`: no button; the dialog footer submits the form by its `id`.
   */
  layout?: 'card' | 'dialog';
  id?: string;
  /** Reports the request state so a dialog footer can show it on its button. */
  onPendingChange?: (pending: boolean) => void;
}

/** Current password, new password twice. Other signed-in devices are signed out on success. */
export function ChangePasswordForm({
  onDone,
  currentLabel = 'Current password',
  submitLabel = 'Change password',
  layout = 'card',
  id,
  onPendingChange,
}: ChangePasswordFormProps) {
  const change = useChangePassword();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [showErrors, setShowErrors] = useState(false);
  const size = layout === 'card' ? 'lg' : 'md';

  useEffect(() => onPendingChange?.(change.isPending), [change.isPending, onPendingChange]);

  const errors = {
    current: !current ? `Enter your ${currentLabel.toLowerCase()}.` : undefined,
    next:
      passwordError(next) ??
      (next === current ? 'Choose a password different from the current one.' : undefined),
    confirm: !confirm
      ? 'Enter the new password again.'
      : confirm !== next
        ? 'The passwords don’t match.'
        : undefined,
  };
  const invalid = Object.values(errors).some(Boolean);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (invalid) {
      setShowErrors(true);
      return;
    }
    change.mutate(
      { current_password: current, new_password: next },
      { onSuccess: () => onDone?.() },
    );
  };

  return (
    <form id={id} onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <Field label={currentLabel} error={showErrors ? errors.current : undefined}>
        <PasswordInput
          size={size}
          autoComplete="current-password"
          autoFocus
          value={current}
          onChange={(e) => {
            setCurrent(e.target.value);
            if (change.isError) change.reset();
          }}
        />
      </Field>
      <Field
        label="New password"
        hint={`At least ${MIN_PASSWORD_LENGTH} characters. A short phrase works well.`}
        error={showErrors ? errors.next : undefined}
      >
        <PasswordInput
          size={size}
          autoComplete="new-password"
          value={next}
          onChange={(e) => setNext(e.target.value)}
        />
      </Field>
      <Field label="Confirm new password" error={showErrors ? errors.confirm : undefined}>
        <PasswordInput
          size={size}
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
      </Field>
      <FormError>{change.isError ? errorMessage(change.error) : null}</FormError>
      {layout === 'card' ? (
        <Button
          type="submit"
          variant="primary"
          size="lg"
          loading={change.isPending}
          className="mt-1"
        >
          {submitLabel}
        </Button>
      ) : null}
    </form>
  );
}
