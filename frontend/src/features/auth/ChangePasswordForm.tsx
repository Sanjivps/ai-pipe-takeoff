import { useState, type FormEvent } from 'react';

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
}

/** Current password, new password twice. Other signed-in devices are signed out on success. */
export function ChangePasswordForm({
  onDone,
  currentLabel = 'Current password',
  submitLabel = 'Save new password',
}: ChangePasswordFormProps) {
  const change = useChangePassword();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [showErrors, setShowErrors] = useState(false);

  const errors = {
    current: !current ? 'Enter your current password.' : undefined,
    next:
      passwordError(next) ??
      (next === current ? 'Choose a password different from the current one.' : undefined),
    confirm: confirm !== next ? 'The passwords don’t match.' : undefined,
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
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <Field label={currentLabel} error={showErrors ? errors.current : undefined}>
        <PasswordInput
          autoComplete="current-password"
          autoFocus
          value={current}
          onChange={(e) => setCurrent(e.target.value)}
        />
      </Field>
      <Field
        label="New password"
        hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}
        error={showErrors ? errors.next : undefined}
      >
        <PasswordInput
          autoComplete="new-password"
          value={next}
          onChange={(e) => setNext(e.target.value)}
        />
      </Field>
      <Field label="Confirm new password" error={showErrors ? errors.confirm : undefined}>
        <PasswordInput
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
      </Field>
      <FormError>{change.isError ? errorMessage(change.error) : null}</FormError>
      <Button type="submit" variant="primary" size="lg" loading={change.isPending}>
        {submitLabel}
      </Button>
    </form>
  );
}
