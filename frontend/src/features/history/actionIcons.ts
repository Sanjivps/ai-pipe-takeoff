/** One icon (and, where it carries meaning, one tone) per kind of change in the history. */
import {
  BadgeCheck,
  BadgeX,
  CheckCircle2,
  Cpu,
  Layers,
  Lock,
  LogIn,
  LogOut,
  Pencil,
  Plus,
  RefreshCw,
  Ruler,
  ScanSearch,
  ShieldAlert,
  Trash2,
  Undo2,
  Upload,
  UserCheck,
  UserX,
  type LucideIcon,
} from 'lucide-react';

import type { AuditAction } from './types';

export const ACTION_ICONS: Record<AuditAction, LucideIcon> = {
  create: Plus,
  update: Pencil,
  delete: Trash2,
  restore: Undo2,
  verify: CheckCircle2,
  bulk: Layers,
  find_similar: ScanSearch,
  scale: Ruler,
  reanalyze: RefreshCw,
  analyze: Cpu,
  upload: Upload,
  approve: BadgeCheck,
  unapprove: BadgeX,
  deactivate: UserX,
  reactivate: UserCheck,
  sign_in: LogIn,
  sign_out: LogOut,
  sign_in_failed: ShieldAlert,
  lock: Lock,
};

export const ACTION_TONES: Partial<Record<AuditAction, string>> = {
  delete: 'text-danger',
  verify: 'text-success',
  approve: 'text-success',
  unapprove: 'text-warning',
  deactivate: 'text-warning',
  reactivate: 'text-success',
  sign_in_failed: 'text-warning',
  lock: 'text-danger',
};
