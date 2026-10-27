import { useState, type FormEvent } from 'react';

import { useLostChange } from '@/api/auth';
import { errorMessage } from '@/api/queryClient';
import { Button, Field, Input } from '@/components/ui';

import { useLogin } from './api';
import { AuthLayout, FormError } from './AuthLayout';
import { PasswordInput } from './PasswordInput';

export interface LoginPageProps {
  /** The previous session ended (expired, signed out elsewhere, password reset). */
  expired?: boolean;
  /** Prefill the email (the account whose session just ended). */
  email?: string;
}

/** Sign-in form. After signing in the app shows the page that was open (or asked for). */
export function LoginPage({ expired = false, email: knownEmail = '' }: LoginPageProps) {
  const login = useLogin();
  // A change refused because the session had ended (not saved: say so).
  const lost = useLostChange();
  const [email, setEmail] = useState(knownEmail);
  const [password, setPassword] = useState('');
  const [missing, setMissing] = useState(false);

  // A new attempt clears the last refusal, so the message never describes stale input.
  const edit = (set: (value: string) => void) => (value: string) => {
    set(value);
    if (login.isError) login.reset();
  };

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!email.trim() || !password) {
      setMissing(true);
      return;
    }
    login.mutate({ email: email.trim(), password });
  };

  return (
    <AuthLayout
      title="Sign in"
      description={
        expired && lost
          ? `Your session has ended, so your last change (${lost}) wasn’t saved. Sign in again, then make it again.`
          : expired
            ? 'Your session has ended. Sign in again to pick up where you left off.'
            : 'Use the email and password your admin gave you.'
      }
      footer="Forgot your password? Ask an admin to reset it."
    >
      <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
        <Field label="Email" error={missing && !email.trim() ? 'Enter your email.' : undefined}>
          <Input
            type="email"
            size="lg"
            autoComplete="username"
            autoFocus={!knownEmail}
            value={email}
            onChange={(e) => edit(setEmail)(e.target.value)}
          />
        </Field>
        <Field label="Password" error={missing && !password ? 'Enter your password.' : undefined}>
          <PasswordInput
            size="lg"
            autoComplete="current-password"
            autoFocus={Boolean(knownEmail)}
            value={password}
            onChange={(e) => edit(setPassword)(e.target.value)}
          />
        </Field>
        <FormError>{login.isError ? errorMessage(login.error) : null}</FormError>
        <Button
          type="submit"
          variant="primary"
          size="lg"
          loading={login.isPending}
          className="mt-1"
        >
          Sign in
        </Button>
      </form>
    </AuthLayout>
  );
}
