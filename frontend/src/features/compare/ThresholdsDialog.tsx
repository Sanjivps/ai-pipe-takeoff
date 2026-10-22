/**
 * The acceptance thresholds agreed with the client (docs/ACCEPTANCE.md). Saved with the manual
 * takeoff's comparison settings so the checklist and the feasibility report measure against them.
 */
import { useEffect, useState } from 'react';

import { Button, Dialog, DialogContent, NumberInput } from '@/components/ui';

import { useUpdateBenchmark } from './api';
import type { BenchmarkSettings } from './types';

type ThresholdKey =
  | 'accept_total_lf_pct'
  | 'accept_system_lf_pct'
  | 'accept_size_lf_pct'
  | 'accept_size_min_lf'
  | 'accept_fitting_type_pct'
  | 'accept_review_minutes_per_sheet';

const FIELDS: { key: ThresholdKey; label: string; hint: string; suffix: string; max: number }[] = [
  {
    key: 'accept_total_lf_pct',
    label: 'Total pipe length',
    hint: 'Within this much of the manual takeoff',
    suffix: '%',
    max: 100,
  },
  {
    key: 'accept_system_lf_pct',
    label: 'Pipe length per system',
    hint: 'Every system within',
    suffix: '%',
    max: 100,
  },
  {
    key: 'accept_size_lf_pct',
    label: 'Pipe length per size',
    hint: 'Every system and size within',
    suffix: '%',
    max: 100,
  },
  {
    key: 'accept_size_min_lf',
    label: 'Least pipe per size checked',
    hint: 'Sizes with less pipe are left out',
    suffix: 'LF',
    max: 100000,
  },
  {
    key: 'accept_fitting_type_pct',
    label: 'Fittings per type',
    hint: 'Every fitting type within',
    suffix: '%',
    max: 100,
  },
  {
    key: 'accept_review_minutes_per_sheet',
    label: 'Review time per sheet',
    hint: 'At most, from the change history',
    suffix: 'min',
    max: 10000,
  },
];

export function ThresholdsDialog({
  open,
  onOpenChange,
  projectId,
  benchmarkId,
  settings,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  benchmarkId: string;
  settings: BenchmarkSettings;
}) {
  const update = useUpdateBenchmark(projectId, benchmarkId);
  const [draft, setDraft] = useState<BenchmarkSettings>(settings);

  useEffect(() => {
    if (open) setDraft(settings);
  }, [open, settings]);

  const save = async () => {
    await update.mutateAsync({ settings: draft });
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Acceptance thresholds"
        description="Agree these with the client after testing on representative drawings. Fixture counts are always checked for an exact match."
        footer={
          <div className="flex w-full justify-end gap-2">
            <Button variant="secondary" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button variant="primary" loading={update.isPending} onClick={() => void save()}>
              Save thresholds
            </Button>
          </div>
        }
      >
        <div className="flex flex-col gap-3">
          {FIELDS.map((f) => (
            <label key={f.key} className="flex items-center justify-between gap-4 text-sm">
              <span>
                <span className="font-medium text-ink">{f.label}</span>
                <span className="block text-xs text-ink-subtle">{f.hint}</span>
              </span>
              <NumberInput
                value={draft[f.key]}
                onChange={(v) => setDraft({ ...draft, [f.key]: v ?? 0 })}
                min={0}
                max={f.max}
                suffix={f.suffix}
                allowEmpty={false}
                className="w-28"
                aria-label={f.label}
              />
            </label>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}
