import { KeyRound, LogOut, ShieldCheck, Users } from 'lucide-react';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';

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
} from '@/components/ui';
import { toast } from '@/components/ui/toast-store';
import { cn } from '@/lib/cn';

import { ROLE_LABELS, useLogout } from './api';
import { useAuth } from './auth-context';
import { ChangePasswordForm } from './ChangePasswordForm';
import { SetupForm } from './SetupForm';

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? [parts[0], parts[parts.length - 1]] : parts.slice(0, 1);
  return letters.map((p) => p?.[0]?.toUpperCase() ?? '').join('') || '?';
}

/**
 * Top-bar account control: name, role and a "View only" badge for viewers; change password,
 * manage users (admins) and sign out. On an install without accounts it offers to set them up.
 */
export function UserMenu({ className }: { className?: string }) {
  const auth = useAuth();
  const navigate = useNavigate();
  const logout = useLogout({ onSignedOut: () => navigate('/', { replace: true }) });
  const [changing, setChanging] = useState(false);
  const [settingUp, setSettingUp] = useState(false);

  if (!auth) return null;
  const { user, status } = auth;

  if (!user) {
    if (status.mode !== 'open' && status.mode !== 'password') return null;
    return (
      <>
        <Button
          size="sm"
          variant="ghost"
          leftIcon={<ShieldCheck />}
          className={className}
          aria-label="Set up sign-in"
          onClick={() => setSettingUp(true)}
        >
          <span className="hidden sm:inline">Set up sign-in</span>
          <span className="sm:hidden">Sign-in</span>
        </Button>
        <Dialog open={settingUp} onOpenChange={setSettingUp}>
          <DialogContent
            title="Set up sign-in"
            size="sm"
            description={
              status.mode === 'password'
                ? 'Create the first admin account. Afterwards everyone signs in with their own account instead of the shared team password.'
                : 'Create the first admin account. Afterwards everyone signs in with their own account, and you can add your team.'
            }
          >
            <div className="pb-2">
              <SetupForm
                onDone={() => {
                  setSettingUp(false);
                  toast.success('Sign-in is set up', 'Add your team from Manage users.');
                }}
              />
            </div>
          </DialogContent>
        </Dialog>
      </>
    );
  }

  const viewer = user.role === 'viewer';
  return (
    <div className={cn('flex items-center gap-2', className)}>
      {viewer ? (
        <Badge tone="warning" title="You can look and export, but not change anything.">
          View only
        </Badge>
      ) : null}
      <DropdownMenu>
        <DropdownMenuTrigger
          className="focus-ring inline-flex h-8 items-center gap-2 rounded px-1.5 text-sm text-ink hover:bg-muted"
          aria-label={`Account: ${user.name} (${ROLE_LABELS[user.role]})`}
        >
          <span
            aria-hidden="true"
            className="flex size-6 items-center justify-center rounded-full bg-accent-subtle text-[11px] font-semibold text-accent-fg"
          >
            {initials(user.name)}
          </span>
          <span className="hidden max-w-[12rem] truncate md:inline">{user.name}</span>
        </DropdownMenuTrigger>
        <DropdownMenuContent className="w-60">
          <div className="px-2 pb-2 pt-1.5">
            <p className="truncate text-sm font-medium text-ink">{user.name}</p>
            <p className="truncate text-xs text-ink-subtle">{user.email}</p>
            <p className="mt-1 text-xs text-ink-muted">{ROLE_LABELS[user.role]}</p>
          </div>
          <DropdownMenuSeparator />
          {auth.isAdmin ? (
            <DropdownMenuItem icon={<Users />} onSelect={() => navigate('/admin/users')}>
              Manage users
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuItem icon={<KeyRound />} onSelect={() => setChanging(true)}>
            Change password
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem icon={<LogOut />} onSelect={() => logout.mutate()}>
            Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={changing} onOpenChange={setChanging}>
        <DialogContent
          title="Change password"
          size="sm"
          description="You stay signed in here; other devices are signed out."
        >
          <div className="pb-2">
            <ChangePasswordForm
              onDone={() => {
                setChanging(false);
                toast.success('Password changed');
              }}
            />
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
