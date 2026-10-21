/**
 * Filterable list of fixture or fitting types, used by the Count fixture / Add fitting tools
 * and the Count by example dialog. Type to filter, Enter picks the first match.
 */
import { Search } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';

import { Input } from '@/components/ui';
import { cn } from '@/lib/cn';

export interface TypeOption {
  code: string;
  name: string;
  /** Secondary text, e.g. plan tags "WC, W.C.". */
  hint?: string;
  icon?: ReactNode;
}

export function TypePicker({
  options,
  value,
  onPick,
  label,
  autoFocus = true,
}: {
  options: readonly TypeOption[];
  value: string | null;
  onPick: (code: string) => void;
  label: string;
  autoFocus?: boolean;
}) {
  const [query, setQuery] = useState('');
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter(
      (o) =>
        o.name.toLowerCase().includes(q) ||
        o.code.toLowerCase().includes(q) ||
        (o.hint ?? '').toLowerCase().includes(q),
    );
  }, [options, query]);

  return (
    <div className="flex flex-col gap-2">
      <Input
        size="sm"
        aria-label={`Filter ${label.toLowerCase()}`}
        placeholder="Filter…"
        leftIcon={<Search />}
        value={query}
        autoFocus={autoFocus}
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && filtered[0]) {
            e.preventDefault();
            onPick(filtered[0].code);
          }
        }}
      />
      <ul role="listbox" aria-label={label} className="-mx-1 max-h-72 overflow-y-auto">
        {filtered.map((o) => (
          <li key={o.code} role="option" aria-selected={o.code === value}>
            <button
              type="button"
              onClick={() => onPick(o.code)}
              className={cn(
                'focus-ring flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-muted',
                o.code === value && 'bg-accent-subtle text-accent-fg hover:bg-accent-subtle',
              )}
            >
              {o.icon}
              <span className="min-w-0 flex-1 truncate">{o.name}</span>
              {o.hint ? <span className="shrink-0 text-xs text-ink-subtle">{o.hint}</span> : null}
            </button>
          </li>
        ))}
        {filtered.length === 0 ? (
          <li className="px-2 py-3 text-sm text-ink-subtle">No type matches “{query}”.</li>
        ) : null}
      </ul>
    </div>
  );
}
