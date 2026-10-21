import { KeyRound, MoreHorizontal, ShieldAlert, UserCheck, UserPlus, UserX } from 'lucide-react';
import { useState } from 'react';

import { ErrorPanel, PageContainer, PageHeader, useBreadcrumbs } from '@/components/layout';
import {
  Badge,
  Button,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  Select,
  Skeleton,
  Table,
  TableContainer,
  TBody,
  TD,
  TH,
  THead,
  TR,
} from '@/components/ui';
import { toast } from '@/components/ui/toast-store';
import { ROLE_DESCRIPTIONS, ROLE_LABELS, type Role } from '@/features/auth/api';
import { useAuth } from '@/features/auth/auth-context';
import { formatDateTime, formatRelativeDate } from '@/lib/format';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import { AccountActivity } from './AccountActivity';
import { useDeactivateUser, useUpdateUser, useUsers, type UserOut, type UserResult } from './api';
import { ROLE_OPTIONS } from './roles';
import { AddUserDialog, TemporaryPasswordDialog } from './UserDialogs';

type Pending = { kind: 'reset' | 'deactivate'; user: UserOut } | null;

/** Admins: who can sign in and what they can do. */
export function UsersPage() {
  useBreadcrumbs([{ label: 'Users' }]);
  useDocumentTitle('Users');
  const auth = useAuth();
  const isAdmin = auth?.isAdmin ?? false;
  const users = useUsers(isAdmin);
  const update = useUpdateUser();
  const deactivate = useDeactivateUser();
  const [adding, setAdding] = useState(false);
  const [pending, setPending] = useState<Pending>(null);
  const [shown, setShown] = useState<{ result: UserResult; reason: 'created' | 'reset' } | null>(
    null,
  );

  if (!isAdmin) {
    return (
      <PageContainer>
        <EmptyState
          icon={<ShieldAlert />}
          title="Only admins can manage users"
          description={
            auth?.user
              ? 'Ask an admin if you need to add someone or change a role.'
              : 'Set up sign-in first: use “Set up sign-in” in the top bar to create the admin account.'
          }
        />
      </PageContainer>
    );
  }

  const me = auth?.user?.id;
  const list = users.data ?? [];
  const activeCount = list.filter((u) => u.active).length;

  const changeRole = (user: UserOut, role: Role) => {
    if (role === user.role) return;
    update.mutate(
      { id: user.id, role },
      { onSuccess: () => toast.success(`${user.name} is now ${ROLE_LABELS[role].toLowerCase()}`) },
    );
  };

  const confirmPending = async () => {
    if (!pending) return;
    const { kind, user } = pending;
    if (kind === 'reset') {
      const result = await update.mutateAsync({ id: user.id, reset_password: true });
      setShown({ result, reason: 'reset' });
    } else {
      await deactivate.mutateAsync(user.id);
      toast.success(`${user.name} can no longer sign in`);
    }
  };

  return (
    <PageContainer className="flex flex-col gap-5">
      <PageHeader
        title="Users"
        description="Everyone who can sign in to this workspace, and what they can do."
        meta={
          users.data ? (
            <span>
              {activeCount} active {activeCount === 1 ? 'user' : 'users'}
            </span>
          ) : null
        }
        actions={
          <Button variant="primary" leftIcon={<UserPlus />} onClick={() => setAdding(true)}>
            Add user
          </Button>
        }
      />

      <dl className="grid gap-3 text-sm sm:grid-cols-3">
        {(['admin', 'estimator', 'viewer'] as const).map((role) => (
          <div key={role} className="rounded-md border border-line bg-surface px-3 py-2">
            <dt className="font-medium text-ink">{ROLE_LABELS[role]}</dt>
            <dd className="text-ink-muted">{ROLE_DESCRIPTIONS[role]}</dd>
          </div>
        ))}
      </dl>

      {users.isError ? (
        <ErrorPanel error={users.error} onRetry={() => void users.refetch()} />
      ) : (
        <TableContainer>
          <Table aria-label="Users">
            <THead>
              <tr>
                <TH>Name</TH>
                <TH width={170}>Role</TH>
                <TH width={170}>Status</TH>
                <TH width={150} className="hidden md:table-cell">
                  Last sign-in
                </TH>
                <TH width={56}>
                  <span className="sr-only">Actions</span>
                </TH>
              </tr>
            </THead>
            <TBody>
              {users.isPending
                ? [0, 1, 2].map((i) => (
                    <TR key={i}>
                      <TD colSpan={5}>
                        <Skeleton className="h-4 w-1/2" />
                      </TD>
                    </TR>
                  ))
                : list.map((user) => (
                    <UserRow
                      key={user.id}
                      user={user}
                      isMe={user.id === me}
                      onRole={(role) => changeRole(user, role)}
                      onReset={() => setPending({ kind: 'reset', user })}
                      onDeactivate={() => setPending({ kind: 'deactivate', user })}
                      onReactivate={() =>
                        update.mutate(
                          { id: user.id, active: true },
                          { onSuccess: () => toast.success(`${user.name} can sign in again`) },
                        )
                      }
                    />
                  ))}
            </TBody>
          </Table>
        </TableContainer>
      )}

      <AccountActivity />

      <AddUserDialog
        open={adding}
        onOpenChange={setAdding}
        onCreated={(result) => setShown({ result, reason: 'created' })}
      />
      <TemporaryPasswordDialog
        result={shown?.result ?? null}
        reason={shown?.reason ?? 'created'}
        onClose={() => setShown(null)}
      />
      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open) setPending(null);
        }}
        title={
          pending?.kind === 'reset'
            ? `Reset ${pending.user.name}’s password?`
            : `Deactivate ${pending?.user.name ?? ''}?`
        }
        description={
          pending?.kind === 'reset'
            ? 'They’ll be signed out and get a new temporary password to sign in with. This also unlocks the account.'
            : 'They’ll be signed out and can’t sign in. Their name stays on their past work. You can reactivate them later.'
        }
        confirmLabel={pending?.kind === 'reset' ? 'Reset password' : 'Deactivate'}
        tone={pending?.kind === 'deactivate' ? 'danger' : 'default'}
        onConfirm={confirmPending}
      />
    </PageContainer>
  );
}

function UserRow({
  user,
  isMe,
  onRole,
  onReset,
  onDeactivate,
  onReactivate,
}: {
  user: UserOut;
  isMe: boolean;
  onRole: (role: Role) => void;
  onReset: () => void;
  onDeactivate: () => void;
  onReactivate: () => void;
}) {
  const locked = user.locked_until !== null;
  return (
    <TR className={user.active ? undefined : '[&_td]:text-ink-subtle'}>
      <TD>
        <div className="flex min-w-0 flex-col">
          <span className="truncate font-medium">
            {user.name}
            {isMe ? (
              <span className="ml-1.5 text-xs font-normal text-ink-subtle">(you)</span>
            ) : null}
          </span>
          <span className="truncate text-xs text-ink-subtle">{user.email}</span>
        </div>
      </TD>
      <TD>
        {isMe || !user.active ? (
          <span>{ROLE_LABELS[user.role]}</span>
        ) : (
          <Select<Role>
            size="sm"
            aria-label={`Role for ${user.name}`}
            value={user.role}
            onValueChange={onRole}
            options={ROLE_OPTIONS}
          />
        )}
      </TD>
      <TD>
        {!user.active ? (
          <Badge>Deactivated</Badge>
        ) : locked ? (
          <Badge tone="danger" title={`Locked until ${formatDateTime(user.locked_until)}`}>
            Locked
          </Badge>
        ) : user.must_change_password ? (
          <Badge tone="warning" title="Signs in with a temporary password next time">
            Temporary password
          </Badge>
        ) : (
          <Badge tone="success" dot>
            Active
          </Badge>
        )}
      </TD>
      <TD muted className="hidden md:table-cell" title={formatDateTime(user.last_login_at)}>
        {user.last_login_at ? formatRelativeDate(user.last_login_at) : 'Never'}
      </TD>
      <TD align="right">
        {isMe ? null : (
          <DropdownMenu>
            <DropdownMenuTrigger
              className="focus-ring inline-flex size-7 items-center justify-center rounded text-ink-subtle hover:bg-muted hover:text-ink"
              aria-label={`Actions for ${user.name}`}
            >
              <MoreHorizontal className="size-4" aria-hidden="true" />
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem icon={<KeyRound />} onSelect={onReset}>
                {locked ? 'Unlock and reset password' : 'Reset password'}
              </DropdownMenuItem>
              {user.active ? (
                <DropdownMenuItem icon={<UserX />} danger onSelect={onDeactivate}>
                  Deactivate
                </DropdownMenuItem>
              ) : (
                <DropdownMenuItem icon={<UserCheck />} onSelect={onReactivate}>
                  Reactivate
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </TD>
    </TR>
  );
}
