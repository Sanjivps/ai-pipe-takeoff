import { Check, Copy } from 'lucide-react';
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
        description="They’ll get a temporary password to sign in with, then choose their own."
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
        <form
          id="add-user-form"
          onSubmit={onSubmit}
          noValidate
          className="flex flex-col gap-4 pb-2"
        >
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

/** Shows a temporary password once, with a copy button. */
export function TemporaryPasswordDialog({
  result,
  onClose,
  reason,
}: {
  result: UserResult | null;
  onClose: () => void;
  reason: 'created' | 'reset';
}) {
  const [copied, setCopied] = useState(false);
  const password = result?.temporary_password ?? '';

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(password);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <Dialog
      open={Boolean(result?.temporary_password)}
      onOpenChange={(open) => {
        if (!open) {
          setCopied(false);
          onClose();
        }
      }}
    >
      <DialogContent
        title={reason === 'created' ? 'User added' : 'Password reset'}
        size="sm"
        description={
          result ? (
            <>
              Give <span className="font-medium text-ink">{result.user.name}</span> this temporary
              password. They’ll choose their own when they sign in at {window.location.origin}.
            </>
          ) : null
        }
        footer={
          <Button
            variant="primary"
            onClick={() => {
              setCopied(false);
              onClose();
            }}
          >
            Done
          </Button>
        }
      >
        <div className="flex flex-col gap-3 pb-2">
          <div className="flex items-center gap-2">
            <code
              aria-label="Temporary password"
              className="num flex-1 select-all rounded border border-line bg-subtle px-3 py-2 font-mono text-base tracking-wide text-ink"
            >
              {password}
            </code>
            <Button
              leftIcon={copied ? <Check /> : <Copy />}
              onClick={() => void copy()}
              aria-label="Copy temporary password"
            >
              {copied ? 'Copied' : 'Copy'}
            </Button>
          </div>
          <p className="text-xs text-ink-subtle">
            Sign-in email: {result?.user.email}. This password isn’t shown again; reset it if it’s
            lost.
          </p>
        </div>
      </DialogContent>
    </Dialog>
  );
}
