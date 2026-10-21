import { useState, type FormEvent } from 'react';

import { errorMessage } from '@/api/queryClient';
import { Button, Field, Input } from '@/components/ui';

import { useSetupFirstAdmin } from './api';
import { FormError } from './AuthLayout';
import { PasswordInput } from './PasswordInput';
import { emailError, MIN_PASSWORD_LENGTH, passwordError } from './passwordRules';

/** Name, email and password of the first admin. Creating it signs you in. */
export function SetupForm({ onDone }: { onDone?: () => void }) {
  const setup = useSetupFirstAdmin();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [showErrors, setShowErrors] = useState(false);

  const errors = {
    name: !name.trim() ? 'Enter your name.' : undefined,
    email: emailError(email),
    password: passwordError(password),
    confirm: confirm !== password ? 'The passwords don’t match.' : undefined,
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
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <Field label="Your name" error={showErrors ? errors.name : undefined}>
        <Input
          autoComplete="name"
          autoFocus
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      <Field label="Email" error={showErrors ? errors.email : undefined}>
        <Input
          type="email"
          autoComplete="username"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </Field>
      <Field
        label="Password"
        hint={`At least ${MIN_PASSWORD_LENGTH} characters. A short phrase works well.`}
        error={showErrors ? errors.password : undefined}
      >
        <PasswordInput
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </Field>
      <Field label="Confirm password" error={showErrors ? errors.confirm : undefined}>
        <PasswordInput
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
      </Field>
      <FormError>{setup.isError ? errorMessage(setup.error) : null}</FormError>
      <Button type="submit" variant="primary" size="lg" loading={setup.isPending}>
        Create admin account
      </Button>
    </form>
  );
}
