import { Check, ClipboardList, Copy } from 'lucide-react';
import { useState, type FormEvent } from 'react';

import { errorMessage } from '@/api/queryClient';
import { Button, Dialog, DialogContent, Field, Input, Select } from '@/components/ui';
import { ROLE_DESCRIPTIONS, type Role } from '@/features/auth/api';
import { FormError } from '@/features/auth/AuthLayout';
import { emailError } from '@/features/auth/passwordRules';

import { useCreateUser, type UserResult } from './api';
import { ROLE_OPTIONS } from './roles';

/** Name, email and role. The server generates a temporary password that is shown once. */
export function AddUserDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (result: UserResult) => void;
}) {
  const create = useCreateUser();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<Role>('estimator');
  const [showErrors, setShowErrors] = useState(false);

  const errors = {
    name: !name.trim() ? 'Enter their name.' : undefined,
    email: emailError(email),
  };

  const reset = () => {
    setName('');
    setEmail('');
    setRole('estimator');
    setShowErrors(false);
    create.reset();
  };

  const close = () => {
    if (create.isPending) return;
    onOpenChange(false);
    reset();
  };

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (errors.name || errors.email) {
      setShowErrors(true);
      return;
    }
    create.mutate(
      { name: name.trim(), email: email.trim(), role },
      {
        onSuccess: (result) => {
          onOpenChange(false);
          reset();
          onCreated(result);
        },
      },
    );
  };

  return (
    <Dialog open={open} onOpenChange={(next) => (next ? onOpenChange(true) : close())}>
      <DialogContent
        title="Add user"
        description="They get a temporary password and choose their own the first time they sign in."
        preventOutsideClose={create.isPending}
        footer={
          <>
            <Button onClick={close} disabled={create.isPending}>
              Cancel
            </Button>
            <Button type="submit" form="add-user-form" variant="primary" loading={create.isPending}>
              Add user
            </Button>
          </>
        }
      >
        <form id="add-user-form" onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
          <Field label="Name" required error={showErrors ? errors.name : undefined}>
            <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Email" required error={showErrors ? errors.email : undefined}>
            <Input
              type="email"
              autoComplete="off"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
          <Field label="Role" hint={ROLE_DESCRIPTIONS[role]}>
            <Select<Role> value={role} onValueChange={setRole} options={ROLE_OPTIONS} />
          </Field>
          <FormError>{create.isError ? errorMessage(create.error) : null}</FormError>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Shows a temporary password once, with copy buttons for it and for full sign-in details. */
export function TemporaryPasswordDialog({
  result,
  onClose,
  reason,
}: {
  result: UserResult | null;
  onClose: () => void;
  reason: 'created' | 'reset';
}) {
  const [copied, setCopied] = useState<'password' | 'details' | null>(null);
  const password = result?.temporary_password ?? '';
  const address = window.location.origin;

  const copy = async (what: 'password' | 'details') => {
    const text =
      what === 'password'
        ? password
        : [
            `Sign in to Estimator at ${address}`,
            `Email: ${result?.user.email ?? ''}`,
            `Temporary password: ${password}`,
            'You’ll choose your own password after signing in.',
          ].join('\n');
    try {
      await navigator.clipboard.writeText(text);
      setCopied(what);
    } catch {
      setCopied(null);
    }
  };

  const close = () => {
    setCopied(null);
    onClose();
  };

  return (
    <Dialog
      open={Boolean(result?.temporary_password)}
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent
        title={reason === 'created' ? 'User added' : 'Password reset'}
        description={
          result ? (
            <>
              Give <span className="font-medium text-ink">{result.user.name}</span> this temporary
              password. They choose their own the first time they sign in.
            </>
          ) : null
        }
        footer={
          <>
            <Button
              leftIcon={copied === 'details' ? <Check /> : <ClipboardList />}
              onClick={() => void copy('details')}
            >
              {copied === 'details' ? 'Copied' : 'Copy sign-in details'}
            </Button>
            <Button variant="primary" onClick={close} data-autofocus>
              Done
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-4">
          <div className="flex items-center gap-2">
            <code
              aria-label="Temporary password"
              className="num flex h-10 flex-1 select-all items-center rounded border border-line bg-subtle px-3 font-mono text-base tracking-wide text-ink"
            >
              {password}
            </code>
            <Button
              size="lg"
              leftIcon={copied === 'password' ? <Check /> : <Copy />}
              onClick={() => void copy('password')}
              aria-label="Copy temporary password"
            >
              {copied === 'password' ? 'Copied' : 'Copy'}
            </Button>
          </div>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
            <dt className="text-ink-muted">Sign-in address</dt>
            <dd className="min-w-0 truncate text-ink">{address}</dd>
            <dt className="text-ink-muted">Email</dt>
            <dd className="min-w-0 truncate text-ink">{result?.user.email}</dd>
          </dl>
          <p className="text-xs text-ink-muted">
            This password isn’t shown again. If it’s lost, reset it from the{' '}
            <span aria-hidden="true">⋯</span>
            <span className="sr-only">Actions</span> menu on their row.
          </p>
        </div>
      </DialogContent>
    </Dialog>
  );
}
