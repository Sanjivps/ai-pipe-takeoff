import type { SelectOption } from '@/components/ui';
import { ROLE_DESCRIPTIONS, ROLE_LABELS, type Role } from '@/features/auth/api';

/** Role picker options, most common first. */
export const ROLE_OPTIONS: SelectOption<Role>[] = (['estimator', 'viewer', 'admin'] as const).map(
  (role) => ({ value: role, label: ROLE_LABELS[role], description: ROLE_DESCRIPTIONS[role] }),
);
