import { useEffect, useState, type FormEvent } from 'react';

import { errorMessage } from '@/api/queryClient';
import { Button, Field, Input } from '@/components/ui';

import { useSetupFirstAdmin } from './api';
import { FormError } from './AuthLayout';
import { PasswordInput } from './PasswordInput';
import { emailError, passwordError, passwordHint, usePasswordMinLength } from './passwordRules';

export interface SetupFormProps {
  onDone?: () => void;
  /**
   * `card` (the first-run page): large fields and a full-width button.
   * `dialog`: no button; the dialog footer submits the form by its `id`.
   */
  layout?: 'card' | 'dialog';
  id?: string;
  /** Reports the request state so a dialog footer can show it on its button. */
  onPendingChange?: (pending: boolean) => void;
}

/** Name, email and password of the first admin. Creating it signs you in. */
export function SetupForm({ onDone, layout = 'card', id, onPendingChange }: SetupFormProps) {
  const setup = useSetupFirstAdmin();
  const minLength = usePasswordMinLength();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [showErrors, setShowErrors] = useState(false);
  const size = layout === 'card' ? 'lg' : 'md';

  useEffect(() => onPendingChange?.(setup.isPending), [setup.isPending, onPendingChange]);

  const errors = {
    name: !name.trim() ? 'Enter your name.' : undefined,
    email: emailError(email),
    password: passwordError(password, minLength),
    confirm: !confirm
      ? 'Enter the password again.'
      : confirm !== password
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
    setup.mutate(
      { name: name.trim(), email: email.trim(), password },
      { onSuccess: () => onDone?.() },
    );
  };

  return (
    <form id={id} onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <Field label="Your name" error={showErrors ? errors.name : undefined}>
        <Input
          size={size}
          autoComplete="name"
          autoFocus
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      <Field
        label="Email"
        hint="You’ll sign in with it."
        error={showErrors ? errors.email : undefined}
      >
        <Input
          size={size}
          type="email"
          autoComplete="username"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </Field>
      <Field
        label="Password"
        hint={passwordHint(minLength)}
        error={showErrors ? errors.password : undefined}
      >
        <PasswordInput
          size={size}
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </Field>
      <Field label="Confirm password" error={showErrors ? errors.confirm : undefined}>
        <PasswordInput
          size={size}
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
      </Field>
      <FormError>{setup.isError ? errorMessage(setup.error) : null}</FormError>
      {layout === 'card' ? (
        <Button
          type="submit"
          variant="primary"
          size="lg"
          loading={setup.isPending}
          className="mt-1"
        >
          Create admin account
        </Button>
      ) : null}
    </form>
  );
}
