/**
 * Route `/projects/:projectId/settings`: takeoff defaults, AI assist and material rules.
 *
 * Edits are kept in a local draft and saved together (the API replaces the whole settings
 * object). A bar at the bottom shows unsaved changes; leaving the page with unsaved changes
 * asks first.
 */
import { Plus, RotateCcw } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useBlocker, useParams } from 'react-router-dom';

import { useMeta, useProjectSettings, useUpdateProjectSettings } from '@/api/hooks';
import type { MaterialRule, ProjectSettings } from '@/api/types';
import { ErrorPanel } from '@/components/layout';
import {
  Button,
  ConfirmDialog,
  EmptyState,
  Field,
  NumberInput,
  Skeleton,
  Switch,
  toast,
} from '@/components/ui';
import { useCanEdit } from '@/features/auth';
import { ExcelTemplateCard } from '@/features/exports/ExcelTemplateCard';
import { Callout } from '@/features/projects/Callout';
import { useVocabulary } from '@/lib/systems';

import { MaterialsTable } from './MaterialsTable';
import {
  deepEqual,
  errorCount,
  hasErrors,
  llmOffMessage,
  moveItem,
  newMaterialRule,
  validateSettings,
} from './settingsModel';
import { CouplingSettings, VerticalPipeSettings } from './RiserCouplingSettings';
import { SpecMaterialsSection } from './SpecMaterials';
import { UnitPrices } from './UnitPrices';

export function SettingsTab() {
  const { projectId = '' } = useParams();
  const settings = useProjectSettings(projectId);

  if (settings.isPending) return <SettingsSkeleton />;
  if (!settings.data) {
    return (
      <ErrorPanel
        title="Couldn’t load the project settings"
        error={settings.error}
        onRetry={() => void settings.refetch()}
        showHomeLink={false}
      />
    );
  }
  return <SettingsForm projectId={projectId} saved={settings.data} />;
}

function SettingsForm({ projectId, saved }: { projectId: string; saved: ProjectSettings }) {
  const vocab = useVocabulary();
  const llmReason = useMeta().data?.llm_reason;
  const save = useUpdateProjectSettings(projectId);
  const [draft, setDraft] = useState<ProjectSettings>(saved);
  const [showErrors, setShowErrors] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  // View-only accounts see the settings with every control disabled.
  const readOnly = !useCanEdit();

  // The Excel template saves itself (its own card); only the form's fields count as edits.
  const dirty = !deepEqual(
    { ...draft, export_template: null },
    { ...saved, export_template: null },
  );
  const errors = useMemo(() => validateSettings(draft), [draft]);

  // Server data changed underneath (refetch, another tab): adopt it unless the user is
  // in the middle of editing.
  const lastSaved = useRef(saved);
  const draftRef = useRef(draft);
  draftRef.current = draft;
  useEffect(() => {
    if (lastSaved.current === saved) return;
    if (deepEqual(draftRef.current, lastSaved.current)) setDraft(saved);
    lastSaved.current = saved;
  }, [saved]);

  useUnsavedChangesPrompt(dirty);
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      dirty && currentLocation.pathname !== nextLocation.pathname,
  );

  const set = <K extends keyof ProjectSettings>(key: K, value: ProjectSettings[K]) =>
    setDraft((d) => ({ ...d, [key]: value }));
  const setMaterials = (update: (rules: MaterialRule[]) => MaterialRule[]) =>
    setDraft((d) => ({ ...d, materials: update(d.materials) }));

  const onSave = () => {
    if (hasErrors(errors)) {
      setShowErrors(true);
      toast.warning('Some settings need fixing', 'Correct the highlighted fields, then save.');
      return;
    }
    const body: ProjectSettings = {
      ...draft,
      materials: draft.materials.map((m) => ({ ...m, material: m.material.trim() })),
      levels: (draft.levels ?? []).filter((l) => l.name.trim()),
    };
    save.mutate(body, {
      onSuccess: (result) => {
        setDraft(result);
        setShowErrors(false);
        toast.success('Settings saved', 'The takeoff now uses these settings.');
      },
    });
  };

  const onDiscard = () => {
    setDraft(saved);
    setShowErrors(false);
  };

  const llmUnavailable = vocab.loaded && !vocab.llmAvailable;

  return (
    <div className="flex flex-col gap-8 pb-4">
      <h2 className="sr-only">Settings</h2>
      {readOnly ? (
        <Callout title="View only">
          Your account can see this project’s settings but not change them. Ask an estimator or an
          admin to change them.
        </Callout>
      ) : null}

      <Section
        title="Takeoff defaults"
        description="How measured quantities become material quantities."
      >
        <div className="flex flex-col gap-5 px-4 py-4">
          <div className="grid gap-5 sm:grid-cols-2">
            <Field
              label="Waste factor"
              hint="Added to measured pipe for cut-offs and scrap."
              error={errors.waste}
              disabled={readOnly}
            >
              <div className="w-36">
                <NumberInput
                  value={draft.waste_factor_pct}
                  onChange={(v) => set('waste_factor_pct', v ?? 0)}
                  min={0}
                  max={100}
                  precision={1}
                  suffix="%"
                  allowEmpty={false}
                />
              </div>
            </Field>
            <Field
              label="Hanger spacing"
              hint="One hanger per this many feet of pipe. Enter 0 to leave hangers out."
              error={errors.hanger}
              disabled={readOnly}
            >
              <div className="w-36">
                <NumberInput
                  value={draft.hanger_spacing_ft}
                  onChange={(v) => set('hanger_spacing_ft', v ?? 0)}
                  min={0}
                  max={100}
                  precision={2}
                  suffix="ft"
                  allowEmpty={false}
                />
              </div>
            </Field>
          </div>
          <Switch
            checked={draft.include_existing}
            onCheckedChange={(v) => set('include_existing', v)}
            disabled={readOnly}
            label="Include existing work in totals"
            description="Pipe and fittings marked (E) on the drawings. Leave off when bidding new work only. The Takeoff tab can still show it on demand."
          />
        </div>
      </Section>

      <Section
        title="AI assist"
        description="Uses Claude to read what the drawing geometry alone can’t."
      >
        <div className="flex flex-col gap-4 px-4 py-4">
          <Switch
            checked={draft.use_llm && !llmUnavailable}
            onCheckedChange={(v) => set('use_llm', v)}
            disabled={llmUnavailable || readOnly}
            label="Use AI assist when analyzing drawings"
            description="Reads title blocks, legends and fixture schedules on unclear sheets and double-checks pipe labels. Applies the next time drawings are analyzed."
          />
          {llmUnavailable ? (
            <Callout title="AI assist is off on this server">{llmOffMessage(llmReason)}</Callout>
          ) : null}
        </div>
      </Section>

      <Section
        title="Materials"
        description={`Material${draft.show_pricing ? ', stick length and price' : ' and stick length'} by system and size. Rules are checked top to bottom and the first match is used, so put specific rules above general ones.`}
        actions={
          readOnly ? undefined : (
            <>
              <Button
                variant="ghost"
                size="sm"
                leftIcon={<RotateCcw />}
                onClick={() => setConfirmReset(true)}
              >
                Reset to defaults
              </Button>
              <Button
                size="sm"
                leftIcon={<Plus />}
                onClick={() => setMaterials((rules) => [...rules, newMaterialRule()])}
              >
                Add material
              </Button>
            </>
          )
        }
      >
        {draft.materials.length === 0 ? (
          <EmptyState
            compact
            title="No material rules"
            description="Saving with no rules uses the default materials."
          />
        ) : (
          <div className="overflow-x-auto">
            <MaterialsTable
              rules={draft.materials}
              errors={errors.materials}
              showErrors={showErrors}
              showPricing={draft.show_pricing}
              readOnly={readOnly}
              onChange={(index, patch) =>
                setMaterials((rules) => rules.map((r, i) => (i === index ? { ...r, ...patch } : r)))
              }
              onMove={(index, to) => setMaterials((rules) => moveItem(rules, index, to))}
              onDuplicate={(index) =>
                setMaterials((rules) => {
                  const copy = rules[index];
                  return copy
                    ? [...rules.slice(0, index + 1), { ...copy }, ...rules.slice(index + 1)]
                    : rules;
                })
              }
              onRemove={(index) => setMaterials((rules) => rules.filter((_, i) => i !== index))}
            />
          </div>
        )}
      </Section>

      <SpecMaterialsSection projectId={projectId} readOnly={readOnly} />

      <Section
        title="Vertical pipe"
        description="Risers are counted floor to floor from the riser marks on the plans (UP / DN / VTR notes) and these floor elevations."
      >
        <VerticalPipeSettings
          projectId={projectId}
          levels={draft.levels ?? []}
          typicalHeight={draft.typical_floor_height_ft ?? null}
          readOnly={readOnly}
          onLevels={(levels) => set('levels', levels)}
          onTypicalHeight={(v) => set('typical_floor_height_ft', v)}
        />
      </Section>

      <Section
        title="Couplings"
        description="Couplings are worked out per material from the pipe length and the fittings, with the basis shown on each line."
      >
        <CouplingSettings
          enabled={draft.couplings !== false}
          rules={draft.coupling_rules ?? []}
          readOnly={readOnly}
          onEnabled={(v) => set('couplings', v)}
          onRules={(rules) => set('coupling_rules', rules)}
        />
      </Section>

      <Section
        title="Excel template"
        description="Export straight into your company’s own takeoff form. Upload it once: its columns are matched to the takeoff automatically, and changes here are saved right away."
      >
        <ExcelTemplateCard
          projectId={projectId}
          template={saved.export_template}
          readOnly={readOnly}
        />
      </Section>

      <Section
        title="Pricing"
        description="Optional. Material pricing is not part of the takeoff scope, so prices and cost columns stay out of the takeoff and its exports unless you turn them on."
      >
        <div className="flex flex-col gap-5 px-4 py-4">
          <Switch
            checked={draft.show_pricing}
            onCheckedChange={(v) => set('show_pricing', v)}
            disabled={readOnly}
            label="Enable pricing columns (optional, not part of the takeoff scope)"
            description="Adds $ per foot to the material rules, prices for fittings and fixtures, and cost columns to the takeoff and its exports."
          />
          {draft.show_pricing ? (
            <UnitPrices
              fittingCosts={draft.fitting_unit_cost}
              fixtureCosts={draft.fixture_unit_cost}
              onFittingChange={(costs) => set('fitting_unit_cost', costs)}
              onFixtureChange={(costs) => set('fixture_unit_cost', costs)}
              readOnly={readOnly}
            />
          ) : null}
        </div>
      </Section>

      {dirty ? (
        <div
          role="region"
          aria-label="Unsaved changes"
          className="sticky bottom-4 z-20 flex items-center justify-between gap-4 rounded-md border border-line-strong bg-surface px-4 py-3 shadow-popover"
        >
          <p className="flex items-center gap-2 text-sm text-ink">
            <span aria-hidden="true" className="size-2 rounded-full bg-warning" />
            {showErrors && hasErrors(errors)
              ? `Unsaved changes: ${errorCount(errors)} ${errorCount(errors) === 1 ? 'field needs' : 'fields need'} fixing`
              : 'Unsaved changes'}
          </p>
          <div className="flex items-center gap-2">
            <Button onClick={onDiscard} disabled={save.isPending}>
              Discard
            </Button>
            <Button variant="primary" onClick={onSave} loading={save.isPending}>
              Save changes
            </Button>
          </div>
        </div>
      ) : null}

      <ConfirmDialog
        open={confirmReset}
        onOpenChange={setConfirmReset}
        title="Reset materials to the defaults?"
        description="This project’s material rules, stick lengths and prices are replaced with the standard set, and saved right away."
        confirmLabel="Reset materials"
        tone="danger"
        onConfirm={async () => {
          const result = await save.mutateAsync({ ...saved, materials: [] });
          setDraft((d) => ({ ...d, materials: result.materials }));
          toast.success('Materials reset to defaults');
        }}
      />

      <ConfirmDialog
        open={blocker.state === 'blocked'}
        onOpenChange={(open) => !open && blocker.reset?.()}
        title="Leave without saving?"
        description="Your changes to the project settings will be lost."
        confirmLabel="Discard changes"
        cancelLabel="Keep editing"
        tone="danger"
        onConfirm={() => blocker.proceed?.()}
      />
    </div>
  );
}

/** Ask the browser to confirm closing or reloading the tab while there are unsaved edits. */
function useUnsavedChangesPrompt(dirty: boolean) {
  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirty]);
}

function Section({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const id = `settings-${title.toLowerCase().replace(/\W+/g, '-')}`;
  return (
    <section
      aria-labelledby={id}
      className="grid gap-4 lg:grid-cols-[240px_minmax(0,1fr)] lg:gap-8"
    >
      <div>
        <h3 id={id} className="text-lg font-semibold text-ink">
          {title}
        </h3>
        <p className="mt-1 text-sm text-ink-muted">{description}</p>
      </div>
      <div className="min-w-0 rounded-md border border-line bg-surface">
        {actions ? (
          <div className="flex items-center justify-end gap-2 border-b border-line px-3 py-2">
            {actions}
          </div>
        ) : null}
        {children}
      </div>
    </section>
  );
}

function SettingsSkeleton() {
  return (
    <div className="flex flex-col gap-8" aria-busy="true" aria-label="Loading settings">
      {[120, 96, 240].map((height, i) => (
        <div key={i} className="grid gap-4 lg:grid-cols-[240px_minmax(0,1fr)] lg:gap-8">
          <div className="flex flex-col gap-2">
            <Skeleton className="h-5 w-32" />
            <Skeleton className="h-3.5 w-52" />
          </div>
          <Skeleton className="w-full rounded-md" style={{ height }} />
        </div>
      ))}
    </div>
  );
}
