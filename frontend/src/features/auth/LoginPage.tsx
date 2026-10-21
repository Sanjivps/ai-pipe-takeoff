import { useState, type FormEvent } from 'react';

import { errorMessage } from '@/api/queryClient';
import { Button, Field, Input } from '@/components/ui';

import { useLogin } from './api';
import { AuthLayout, FormError } from './AuthLayout';
import { PasswordInput } from './PasswordInput';

export interface LoginPageProps {
  /** The previous session ended (expired, signed out elsewhere, password reset). */
  expired?: boolean;
}

/** Sign-in form. After signing in the app shows the page that was open (or asked for). */
export function LoginPage({ expired = false }: LoginPageProps) {
  const login = useLogin();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [missing, setMissing] = useState(false);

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
        expired
          ? 'Your session has ended. Sign in again to pick up where you left off.'
          : 'Use the email and password your admin gave you.'
      }
      footer="Forgot your password? Ask an admin to reset it."
    >
      <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
        <Field label="Email" error={missing && !email.trim() ? 'Enter your email.' : undefined}>
          <Input
            type="email"
            autoComplete="username"
            autoFocus
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Password" error={missing && !password ? 'Enter your password.' : undefined}>
          <PasswordInput
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        <FormError>{login.isError ? errorMessage(login.error) : null}</FormError>
        <Button type="submit" variant="primary" size="lg" loading={login.isPending}>
          Sign in
        </Button>
      </form>
    </AuthLayout>
  );
}
