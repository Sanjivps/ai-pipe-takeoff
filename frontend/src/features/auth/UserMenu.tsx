import {
  ChevronDown,
  Eye,
  Keyboard,
  KeyRound,
  LogOut,
  ShieldCheck,
  UserRound,
  Users,
} from 'lucide-react';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { ServerStatusNote } from '@/components/layout/HealthIndicator';
import { openShortcutsDialog } from '@/components/layout/shortcuts-store';
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Kbd,
  Tooltip,
} from '@/components/ui';
import { toast } from '@/components/ui/toast-store';
import { cn } from '@/lib/cn';

import { ROLE_LABELS, useLogout } from './api';
import { useAuth } from './auth-context';
import { Avatar } from './Avatar';
import { ChangePasswordForm } from './ChangePasswordForm';
import { SetupForm } from './SetupForm';

const triggerClass =
  'focus-ring inline-flex h-8 items-center gap-2 rounded pl-1 pr-1.5 text-sm text-ink transition-colors duration-fast hover:bg-muted data-[state=open]:bg-muted';

/**
 * Top-bar account control: name and role, a "View only" badge for viewers, then change
 * password, manage users (admins), keyboard shortcuts and sign out. On an install without
 * accounts the same place holds a quiet menu that offers to set sign-in up.
 */
export function UserMenu({ className }: { className?: string }) {
  const auth = useAuth();
  const navigate = useNavigate();
  const logout = useLogout({ onSignedOut: () => void navigate('/', { replace: true }) });
  const [changing, setChanging] = useState(false);
  const [settingUp, setSettingUp] = useState(false);

  if (!auth) return null;
  const { user, status } = auth;

  if (!user) {
    if (status.mode !== 'open' && status.mode !== 'password') return null;
    return (
      <>
        <DropdownMenu>
          <DropdownMenuTrigger
            className={cn(triggerClass, 'px-1.5 text-ink-muted', className)}
            aria-label="Workspace: sign-in is off"
          >
            <span className="flex size-6 items-center justify-center rounded-full bg-muted text-ink-subtle">
              <UserRound className="size-3.5" aria-hidden="true" />
            </span>
            <ChevronDown className="size-3.5 text-ink-subtle" aria-hidden="true" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-72">
            <div className="px-2 pb-2 pt-1.5">
              <p className="text-sm font-medium text-ink">Sign-in is off</p>
              <p className="mt-0.5 text-xs text-ink-muted">
                {status.mode === 'password'
                  ? 'Everyone shares one team password. Set up sign-in to give each person their own account and role.'
                  : 'Anyone who can open this address can use Estimator. Set up sign-in to give each person their own account and role.'}
              </p>
            </div>
            <DropdownMenuSeparator />
            <DropdownMenuItem icon={<ShieldCheck />} onSelect={() => setSettingUp(true)}>
              Set up sign-in…
            </DropdownMenuItem>
            <DropdownMenuItem
              icon={<Keyboard />}
              shortcut={<Kbd>?</Kbd>}
              keyshortcuts="?"
              onSelect={openShortcutsDialog}
            >
              Keyboard shortcuts
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <ServerStatusNote />
          </DropdownMenuContent>
        </DropdownMenu>
        <SetupDialog
          open={settingUp}
          onOpenChange={setSettingUp}
          sharedPassword={status.mode === 'password'}
        />
      </>
    );
  }

  const viewer = user.role === 'viewer';
  return (
    <div className={cn('flex items-center gap-2', className)}>
      {viewer ? (
        <Tooltip content="You can open and export everything, but not change it.">
          <span tabIndex={0} className="focus-ring rounded">
            <Badge outline icon={<Eye aria-hidden="true" />}>
              View only
            </Badge>
          </span>
        </Tooltip>
      ) : null}
      <DropdownMenu>
        <DropdownMenuTrigger
          className={triggerClass}
          aria-label={`Account: ${user.name} (${ROLE_LABELS[user.role]})`}
        >
          <Avatar name={user.name} />
          <span className="hidden max-w-[12rem] truncate font-medium md:inline">{user.name}</span>
          <ChevronDown className="size-3.5 text-ink-subtle" aria-hidden="true" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-72">
          <div className="flex items-center gap-3 px-2 pb-2.5 pt-2">
            <Avatar name={user.name} size="lg" />
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-ink">{user.name}</p>
              <p className="truncate text-xs text-ink-muted" title={user.email}>
                {user.email}
              </p>
              <p className="mt-0.5 text-xs text-ink-subtle">{ROLE_LABELS[user.role]}</p>
            </div>
          </div>
          <DropdownMenuSeparator />
          {auth.isAdmin ? (
            <DropdownMenuItem icon={<Users />} onSelect={() => navigate('/admin/users')}>
              Manage users
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuItem icon={<KeyRound />} onSelect={() => setChanging(true)}>
            Change password…
          </DropdownMenuItem>
          <DropdownMenuItem
            icon={<Keyboard />}
            shortcut={<Kbd>?</Kbd>}
            keyshortcuts="?"
            onSelect={openShortcutsDialog}
          >
            Keyboard shortcuts
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem icon={<LogOut />} onSelect={() => logout.mutate()}>
            Sign out
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <ServerStatusNote />
        </DropdownMenuContent>
      </DropdownMenu>
      <ChangePasswordDialog open={changing} onOpenChange={setChanging} />
    </div>
  );
}

function ChangePasswordDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [pending, setPending] = useState(false);
  return (
    <Dialog open={open} onOpenChange={(next) => (pending ? undefined : onOpenChange(next))}>
      <DialogContent
        title="Change password"
        size="sm"
        description="You stay signed in here. Other devices are signed out."
        preventOutsideClose={pending}
        footer={
          <>
            <Button onClick={() => onOpenChange(false)} disabled={pending}>
              Cancel
            </Button>
            <Button type="submit" form="change-password-form" variant="primary" loading={pending}>
              Change password
            </Button>
          </>
        }
      >
        <ChangePasswordForm
          id="change-password-form"
          layout="dialog"
          onPendingChange={setPending}
          onDone={() => {
            onOpenChange(false);
            toast.success('Password changed');
          }}
        />
      </DialogContent>
    </Dialog>
  );
}

function SetupDialog({
  open,
  onOpenChange,
  sharedPassword,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  sharedPassword: boolean;
}) {
  const [pending, setPending] = useState(false);
  return (
    <Dialog open={open} onOpenChange={(next) => (pending ? undefined : onOpenChange(next))}>
      <DialogContent
        title="Set up sign-in"
        size="sm"
        description={
          sharedPassword
            ? 'Create the first admin account. After that, everyone signs in with their own account instead of the team password.'
            : 'Create the first admin account. After that, everyone signs in with their own account.'
        }
        preventOutsideClose={pending}
        footer={
          <>
            <Button onClick={() => onOpenChange(false)} disabled={pending}>
              Cancel
            </Button>
            <Button type="submit" form="setup-sign-in-form" variant="primary" loading={pending}>
              Create admin account
            </Button>
          </>
        }
      >
        <SetupForm
          id="setup-sign-in-form"
          layout="dialog"
          onPendingChange={setPending}
          onDone={() => {
            onOpenChange(false);
            toast.success('Sign-in is set up', 'Add your team from Manage users.');
          }}
        />
      </DialogContent>
    </Dialog>
  );
}
