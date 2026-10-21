/** "Tolerances": how close is a match, and whether existing (E) work is compared. */
import { SlidersHorizontal } from 'lucide-react';
import { useEffect, useState } from 'react';

import {
  Button,
  Popover,
  PopoverContent,
  PopoverTrigger,
  NumberInput,
  SegmentedControl,
} from '@/components/ui';

import { useUpdateBenchmark } from './api';
import { applyToleranceForm, toleranceForm, type ToleranceForm } from './compareModel';
import type { BenchmarkSettings } from './types';

export function TolerancesPopover({
  projectId,
  benchmarkId,
  settings,
}: {
  projectId: string;
  benchmarkId: string;
  settings: BenchmarkSettings;
}) {
  const update = useUpdateBenchmark(projectId, benchmarkId);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState<ToleranceForm>(() => toleranceForm(settings));

  useEffect(() => {
    if (open) setForm(toleranceForm(settings));
  }, [open, settings]);

  const save = async () => {
    await update.mutateAsync({ settings: applyToleranceForm(settings, form) });
    setOpen(false);
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button leftIcon={<SlidersHorizontal />}>Tolerances</Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80" aria-label="Comparison tolerances">
        <div className="flex flex-col gap-4 p-1">
          <div>
            <h3 className="text-sm font-semibold text-ink">When is it a match?</h3>
            <p className="mt-0.5 text-xs text-ink-subtle">
              A row matches when our quantity is this close to the manual takeoff.
            </p>
          </div>
          <label className="flex items-center justify-between gap-4 text-sm">
            <span>Pipe length</span>
            <NumberInput
              value={form.pipePct}
              onChange={(v) => setForm({ ...form, pipePct: v ?? 0 })}
              min={0}
              max={100}
              suffix="%"
              allowEmpty={false}
              className="w-24"
              aria-label="Pipe length tolerance in percent"
            />
          </label>
          <label className="flex items-center justify-between gap-4 text-sm">
            <span>
              or within
              <span className="block text-xs text-ink-subtle">for whole-foot rounding</span>
            </span>
            <NumberInput
              value={form.pipeLf}
              onChange={(v) => setForm({ ...form, pipeLf: v ?? 0 })}
              min={0}
              max={1000}
              suffix="LF"
              allowEmpty={false}
              className="w-24"
              aria-label="Pipe length tolerance in feet"
            />
          </label>
          <label className="flex items-center justify-between gap-4 text-sm">
            <span>
              Fittings, valves, fixtures
              <span className="block text-xs text-ink-subtle">0% = exact count</span>
            </span>
            <NumberInput
              value={form.countPct}
              onChange={(v) => setForm({ ...form, countPct: v ?? 0 })}
              min={0}
              max={100}
              suffix="%"
              allowEmpty={false}
              className="w-24"
              aria-label="Count tolerance in percent"
            />
          </label>
          <div className="flex flex-col gap-1.5 text-sm">
            <span>Existing (E) work</span>
            <SegmentedControl
              value={form.existing}
              onValueChange={(existing) => setForm({ ...form, existing })}
              options={[
                {
                  value: 'auto',
                  label: 'Auto',
                  tooltip: 'Compared when the manual takeoff lists existing work',
                },
                { value: 'on', label: 'Compare' },
                { value: 'off', label: 'Leave out' },
              ]}
              size="sm"
              fullWidth
              aria-label="Existing work"
            />
          </div>
          <div className="flex justify-end gap-2 border-t border-line pt-3">
            <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={update.isPending}
              onClick={() => void save()}
            >
              Apply
            </Button>
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}
