import {
  Info,
  KeyRound,
  MoreHorizontal,
  ShieldAlert,
  UserCheck,
  UserPlus,
  UserX,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { ErrorPanel, PageContainer, PageHeader, useBreadcrumbs } from '@/components/layout';
import {
  Badge,
  Button,
  buttonClasses,
  ConfirmDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
  IconButton,
  Popover,
  PopoverContent,
  PopoverTrigger,
  RowActions,
  Select,
  Table,
  Skeleton,
  TableContainer,
  TBody,
  TD,
  TH,
  THead,
  Tooltip,
  TR,
} from '@/components/ui';
import { toast } from '@/components/ui/toast-store';
import { ROLE_DESCRIPTIONS, ROLE_LABELS, type Role } from '@/features/auth/api';
import { useAuth } from '@/features/auth/auth-context';
import { Avatar } from '@/features/auth/Avatar';
import { cn } from '@/lib/cn';
import { formatDateTime, formatRelativeDate } from '@/lib/format';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import { AccountActivity } from './AccountActivity';
import { useDeactivateUser, useUpdateUser, useUsers, type UserOut, type UserResult } from './api';
import { ROLE_OPTIONS } from './roles';
import { AddUserDialog, TemporaryPasswordDialog } from './UserDialogs';

/** "view-only", "an admin", "an estimator": reads after "is now". */
const roleAfterIsNow = (role: Role) =>
  role === 'viewer' ? 'view-only' : `an ${ROLE_LABELS[role].toLowerCase()}`;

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
  const [resetting, setResetting] = useState<UserOut | null>(null);
  const [deactivating, setDeactivating] = useState<UserOut | null>(null);
  // Making someone an admin hands them every control on this page: it asks first.
  const [promoting, setPromoting] = useState<UserOut | null>(null);
  const [shown, setShown] = useState<{ result: UserResult; reason: 'created' | 'reset' } | null>(
    null,
  );
  // ⌘K "Add user…" links here with ?add=1: open the dialog, then drop the flag from the URL.
  const [params, setParams] = useSearchParams();
  const addRequested = params.get('add') === '1';
  useEffect(() => {
    if (!addRequested) return;
    if (isAdmin) setAdding(true);
    setParams(
      (p) => {
        p.delete('add');
        return p;
      },
      { replace: true },
    );
  }, [addRequested, isAdmin, setParams]);

  if (!isAdmin) {
    return (
      <PageContainer>
        <EmptyState
          icon={<ShieldAlert />}
          title="Only admins can manage users"
          headingLevel={1}
          description={
            auth?.user
              ? 'Ask an admin to add someone or change a role.'
              : 'Set up sign-in first, from the menu at the top right.'
          }
          action={
            <Link to="/" className={buttonClasses({ variant: 'secondary' })}>
              Go to projects
            </Link>
          }
        />
      </PageContainer>
    );
  }

  const me = auth?.user?.id;
  const list = users.data ?? [];
  const activeCount = list.filter((u) => u.active).length;

  const reactivate = (user: UserOut, onDone?: () => void) =>
    update.mutate(
      { id: user.id, active: true },
      {
        onSuccess: () => {
          if (onDone) onDone();
          else toast.success('User reactivated', `${user.name} can sign in again.`);
        },
      },
    );

  const roleChanged = (user: UserOut, role: Role, previous: Role) =>
    toast.undo('Role changed', () => update.mutate({ id: user.id, role: previous }), {
      description: `${user.name} is now ${roleAfterIsNow(role)}.`,
    });

  // Other changes apply at once, with Undo; granting admin asks first (the select keeps
  // showing the current role until it is confirmed).
  const changeRole = (user: UserOut, role: Role) => {
    if (role === user.role) return;
    if (role === 'admin') {
      setPromoting(user);
      return;
    }
    const previous = user.role;
    update.mutate({ id: user.id, role }, { onSuccess: () => roleChanged(user, role, previous) });
  };

  const confirmPromote = async () => {
    if (!promoting) return;
    const user = promoting;
    await update.mutateAsync({ id: user.id, role: 'admin' });
    roleChanged(user, 'admin', user.role);
  };

  // It signs the person out at once, so it asks first; Undo (reactivate) stays in the toast.
  const confirmDeactivate = async () => {
    if (!deactivating) return;
    const user = deactivating;
    await deactivate.mutateAsync(user.id);
    toast.undo('User deactivated', () => reactivate(user, () => undefined), {
      description: `${user.name} is signed out and can’t sign in.`,
    });
  };

  const confirmReset = async () => {
    if (!resetting) return;
    const result = await update.mutateAsync({ id: resetting.id, reset_password: true });
    setShown({ result, reason: 'reset' });
  };

  return (
    <PageContainer className="flex flex-col gap-6">
      <PageHeader
        title="Users"
        meta={
          users.data ? (
            <span className="num">
              {activeCount} active {activeCount === 1 ? 'user' : 'users'}
            </span>
          ) : users.isPending ? (
            // The meta line's height while loading, so the table doesn't move when it lands.
            <Skeleton className="my-0.5 h-4 w-28" />
          ) : null
        }
        actions={
          <Button variant="primary" leftIcon={<UserPlus />} onClick={() => setAdding(true)}>
            Add user
          </Button>
        }
      />

      {users.isError ? (
        <ErrorPanel
          title="Couldn’t load users"
          error={users.error}
          onRetry={() => void users.refetch()}
          showHomeLink={false}
        />
      ) : (
        <TableContainer>
          <Table aria-label="Users" aria-busy={users.isPending || undefined}>
            <THead>
              <tr>
                <TH>Name</TH>
                {/* Starts where the role select's text starts (cell + border + its padding). */}
                <TH width={172} className="pl-[21px]">
                  <span className="inline-flex items-center gap-1">
                    Role
                    <RolesHelp />
                  </span>
                </TH>
                <TH width={168}>Status</TH>
                <TH width={140} className="hidden md:table-cell">
                  Last sign-in
                </TH>
                <TH width={52}>
                  <span className="sr-only">Actions</span>
                </TH>
              </tr>
            </THead>
            <TBody>
              {users.isPending ? (
                <UserSkeletonRows rows={3} />
              ) : (
                list.map((user) => (
                  <UserRow
                    key={user.id}
                    user={user}
                    isMe={user.id === me}
                    onRole={(role) => changeRole(user, role)}
                    onReset={() => setResetting(user)}
                    onDeactivate={() => setDeactivating(user)}
                    onReactivate={() => reactivate(user)}
                  />
                ))
              )}
            </TBody>
          </Table>
        </TableContainer>
      )}

      {/* Below the table: loads alongside it, shown once the table has its rows so it
          doesn't move down when they land. */}
      <AccountActivity hidden={users.isPending} />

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
        open={resetting !== null}
        onOpenChange={(open) => {
          if (!open) setResetting(null);
        }}
        title={`Reset ${resetting?.name ?? ''}’s password?`}
        description={
          resetting?.locked_until
            ? 'This unlocks the account. Their current password stops working, and you’ll get a temporary one to give them.'
            : 'Their current password stops working and they’re signed out. You’ll get a temporary one to give them.'
        }
        confirmLabel="Reset password"
        onConfirm={confirmReset}
      />
      <ConfirmDialog
        open={promoting !== null}
        onOpenChange={(open) => {
          if (!open) setPromoting(null);
        }}
        title={`Make ${promoting?.name ?? ''} an admin?`}
        description="Admins can add and deactivate users, reset passwords and change anyone’s role. This applies right away."
        confirmLabel="Make admin"
        onConfirm={confirmPromote}
      />
      <ConfirmDialog
        open={deactivating !== null}
        onOpenChange={(open) => {
          if (!open) setDeactivating(null);
        }}
        title={`Deactivate ${deactivating?.name ?? ''}?`}
        description="They’re signed out everywhere and can’t sign in. Their work and history stay, and you can reactivate the account later."
        confirmLabel="Deactivate"
        tone="danger"
        onConfirm={confirmDeactivate}
      />
    </PageContainer>
  );
}

/** "What can each role do?" next to the Role column header. */
function RolesHelp() {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <IconButton
          label="What each role can do"
          icon={<Info />}
          size="sm"
          variant="ghost"
          className="-my-1 size-6 text-ink-subtle"
        />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 p-0">
        <dl className="divide-y divide-line">
          {(['admin', 'estimator', 'viewer'] as const).map((role) => (
            <div key={role} className="px-4 py-3">
              <dt className="text-sm font-medium text-ink">{ROLE_LABELS[role]}</dt>
              <dd className="mt-0.5 text-sm font-normal text-ink-muted">
                {ROLE_DESCRIPTIONS[role]}
              </dd>
            </div>
          ))}
        </dl>
      </PopoverContent>
    </Popover>
  );
}

function UserStatus({ user }: { user: UserOut }) {
  if (!user.active) return <Badge outline>Deactivated</Badge>;
  if (user.locked_until) {
    return (
      <Tooltip
        content={`Too many failed sign-ins. Locked until ${formatDateTime(user.locked_until)}.`}
      >
        <span className="inline-flex">
          <Badge tone="danger" dot>
            Locked
          </Badge>
          <span className="sr-only">
            : too many failed sign-ins. Locked until {formatDateTime(user.locked_until)}.
          </span>
        </span>
      </Tooltip>
    );
  }
  if (user.must_change_password && user.password_change_reason === 'policy') {
    return (
      <Tooltip content="Their password no longer meets the password rules. They choose a new one before going on.">
        <span className="inline-flex">
          <Badge tone="info" dot>
            New password needed
          </Badge>
          <span className="sr-only">
            : their password no longer meets the password rules. They choose a new one before going
            on.
          </span>
        </span>
      </Tooltip>
    );
  }
  if (user.must_change_password) {
    return (
      <Tooltip content="They choose their own password the next time they sign in.">
        <span className="inline-flex">
          <Badge tone="info" dot>
            Temporary password
          </Badge>
          <span className="sr-only">
            : they choose their own password the next time they sign in.
          </span>
        </span>
      </Tooltip>
    );
  }
  return (
    <Badge tone="success" dot>
      Active
    </Badge>
  );
}

/** Loading rows the height of a user's row (avatar, name and email), so nothing moves on load. */
function UserSkeletonRows({ rows }: { rows: number }) {
  return (
    <>
      {Array.from({ length: rows }, (_, r) => (
        <TR key={r} aria-hidden="true">
          <TD className="py-2">
            <div className="flex h-9 items-center gap-3">
              <Skeleton className="size-8 shrink-0 rounded-full" />
              <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                <Skeleton className={cn('h-3.5', r % 2 ? 'w-28' : 'w-36')} />
                <Skeleton className={cn('h-3', r % 2 ? 'w-40' : 'w-48')} />
              </div>
            </div>
          </TD>
          <TD>
            <Skeleton className="ml-[9px] h-3.5 w-20" />
          </TD>
          <TD>
            <Skeleton className="h-3.5 w-16" />
          </TD>
          <TD className="hidden md:table-cell">
            <Skeleton className="h-3.5 w-20" />
          </TD>
          <TD />
        </TR>
      ))}
    </>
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
    <TR>
      <TD className="py-2">
        <div className="flex min-w-0 items-center gap-3">
          <Avatar name={user.name} size="md" muted={!user.active} />
          <div className="flex min-w-0 flex-col">
            <span className={cn('truncate font-medium', !user.active && 'text-ink-muted')}>
              {user.name}
              {isMe ? (
                <span className="ml-1.5 text-xs font-normal text-ink-subtle">(you)</span>
              ) : null}
            </span>
            <span className="truncate text-xs text-ink-muted">{user.email}</span>
          </div>
        </div>
      </TD>
      <TD>
        {isMe || !user.active ? (
          // Same inset as the select's text, so the column lines up.
          <span className={cn('px-[9px]', !user.active && 'text-ink-muted')}>
            {ROLE_LABELS[user.role]}
          </span>
        ) : (
          <Select<Role>
            size="sm"
            aria-label={`Role for ${user.name}`}
            value={user.role}
            onValueChange={onRole}
            options={ROLE_OPTIONS}
            contentClassName="w-72"
            className="w-auto min-w-[8.5rem] border-transparent bg-transparent shadow-none hover:border-line-strong hover:bg-surface data-[state=open]:border-line-strong data-[state=open]:bg-surface"
          />
        )}
      </TD>
      <TD>
        <UserStatus user={user} />
      </TD>
      <TD muted className="hidden md:table-cell">
        {user.last_login_at ? (
          <time dateTime={user.last_login_at} title={formatDateTime(user.last_login_at)}>
            {formatRelativeDate(user.last_login_at)}
          </time>
        ) : (
          'Never'
        )}
      </TD>
      <TD align="right" className="px-2">
        {isMe ? null : (
          // Always shown here (not only on hover): a few rows, and the "User added" dialog
          // points admins to this menu.
          <RowActions className="opacity-100">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton
                  label={`Actions for ${user.name}`}
                  tooltip={false}
                  icon={<MoreHorizontal />}
                  size="sm"
                  variant="ghost"
                  className="text-ink-subtle hover:text-ink data-[state=open]:text-ink"
                />
              </DropdownMenuTrigger>
              <DropdownMenuContent>
                <DropdownMenuItem icon={<KeyRound />} onSelect={onReset}>
                  {locked ? 'Unlock and reset password…' : 'Reset password…'}
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                {user.active ? (
                  <DropdownMenuItem icon={<UserX />} danger onSelect={onDeactivate}>
                    Deactivate…
                  </DropdownMenuItem>
                ) : (
                  <DropdownMenuItem icon={<UserCheck />} onSelect={onReactivate}>
                    Reactivate
                  </DropdownMenuItem>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          </RowActions>
        )}
      </TD>
    </TR>
  );
}
