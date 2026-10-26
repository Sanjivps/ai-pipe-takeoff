/**
 * Route `/projects/:projectId/settings`: takeoff defaults, AI assist, materials (own rules and
 * the ones read from the specifications), vertical pipe, couplings, the Excel template and
 * pricing, with a sticky section list on the left.
 *
 * Two save models, each labelled: most sections edit a local draft that is saved together
 * (the API replaces the whole settings object) from the bar that appears at the bottom
 * (⌘S works too); "Materials from specifications" and "Excel template" save each change
 * right away and say so. Leaving the page with unsaved changes asks first.
 */
import { Check, ChevronRight, Plus, RotateCcw } from 'lucide-react';
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { useBlocker, useLocation, useParams } from 'react-router-dom';

import { useMeta, useProjectSettings, useUpdateProjectSettings } from '@/api/hooks';
import type { MaterialRule, ProjectSettings } from '@/api/types';
import { ErrorPanel, SectionHeader } from '@/components/layout';
import {
  Button,
  Callout,
  Collapse,
  ConfirmDialog,
  EmptyState,
  Field,
  Kbd,
  NumberInput,
  Skeleton,
  Switch,
  toast,
} from '@/components/ui';
import { useAuth, useCanEdit } from '@/features/auth';
import { ExcelTemplateCard } from '@/features/exports/ExcelTemplateCard';
import { cn } from '@/lib/cn';
import { pluralize } from '@/lib/format';
import { prefersReducedMotion } from '@/lib/motion';
import { useHotkeys } from '@/lib/useHotkeys';
import { useVocabulary } from '@/lib/systems';

import { MaterialsTable } from './MaterialsTable';
import { CouplingSettings, HangerSettings, VerticalPipeSettings } from './RiserCouplingSettings';
import {
  deepEqual,
  errorCount,
  hasErrors,
  llmOffMessage,
  moveItem,
  newMaterialRule,
  validateSettings,
} from './settingsModel';
import { SingleStoreyHeights } from './SingleStoreyHeights';
import { SpecMaterialsBody } from './SpecMaterials';
import { UnitPrices } from './UnitPrices';

type SectionKey =
  | 'defaults'
  | 'ai'
  | 'materials'
  | 'specs'
  | 'vertical'
  | 'couplings'
  | 'hangers'
  | 'template'
  | 'pricing';

const SECTIONS: { key: SectionKey; title: string; nav: string }[] = [
  { key: 'defaults', title: 'Takeoff defaults', nav: 'Takeoff defaults' },
  { key: 'ai', title: 'AI assist', nav: 'AI assist' },
  { key: 'materials', title: 'Materials', nav: 'Materials' },
  { key: 'specs', title: 'Materials from specifications', nav: 'From specifications' },
  { key: 'vertical', title: 'Vertical pipe', nav: 'Vertical pipe' },
  { key: 'couplings', title: 'Couplings', nav: 'Couplings' },
  { key: 'hangers', title: 'Hangers', nav: 'Hangers' },
  { key: 'template', title: 'Excel template', nav: 'Excel template' },
  { key: 'pricing', title: 'Pricing', nav: 'Pricing' },
];

const anchor = (key: SectionKey) => `settings-${key}`;

/** The settings fields each draft-saved section edits (for its "Unsaved" mark). */
const FIELDS: Partial<Record<SectionKey, (keyof ProjectSettings)[]>> = {
  defaults: ['waste_factor_pct', 'hanger_spacing_ft', 'include_existing'],
  ai: ['use_llm'],
  materials: ['materials'],
  vertical: ['levels', 'typical_floor_height_ft', 'vertical_heights'],
  couplings: ['couplings', 'coupling_rules'],
  hangers: ['hanger_rules', 'hangers_below_slab'],
  pricing: ['show_pricing', 'fitting_unit_cost', 'fixture_unit_cost'],
};

export function SettingsTab() {
  const { projectId = '' } = useParams();
  const settings = useProjectSettings(projectId);

  return (
    <div className="flex flex-col gap-6">
      <SectionHeader
        title="Settings"
        description="How this project’s quantities are measured, priced and exported."
      />
      {settings.isPending ? (
        <SettingsSkeleton />
      ) : !settings.data ? (
        <ErrorPanel
          title="Couldn’t load the project settings"
          error={settings.error}
          onRetry={() => void settings.refetch()}
          showHomeLink={false}
        />
      ) : (
        <SettingsForm projectId={projectId} saved={settings.data} />
      )}
    </div>
  );
}

function SettingsForm({ projectId, saved }: { projectId: string; saved: ProjectSettings }) {
  const vocab = useVocabulary();
  const llmReason = useMeta().data?.llm_reason;
  const auth = useAuth();
  const save = useUpdateProjectSettings(projectId);
  const [draft, setDraft] = useState<ProjectSettings>(saved);
  const [showErrors, setShowErrors] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  // View-only accounts see the settings with every control disabled.
  const readOnly = !useCanEdit();
  // On an install without accounts, whoever uses the app runs the server.
  const isAdmin = auth?.isAdmin ?? true;

  // The Excel template saves itself (its own card); only the form's fields count as edits.
  const dirty = !deepEqual(
    { ...draft, export_template: null },
    { ...saved, export_template: null },
  );
  const errors = useMemo(() => validateSettings(draft), [draft]);
  const dirtySections = useMemo(() => {
    const out = new Set<SectionKey>();
    for (const [key, fields] of Object.entries(FIELDS) as [
      SectionKey,
      (keyof ProjectSettings)[],
    ][]) {
      if (fields.some((f) => !deepEqual(draft[f], saved[f]))) out.add(key);
    }
    return out;
  }, [draft, saved]);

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

  useHotkeys(
    { 'mod+s': () => (dirty && !save.isPending && !readOnly ? onSave() : undefined) },
    { allowInInputs: true },
  );

  const llmUnavailable = vocab.loaded && !vocab.llmAvailable;
  const savesRightAway = <SavesRightAway />;
  const unsaved = (key: SectionKey) => (dirtySections.has(key) ? <UnsavedMark /> : null);

  return (
    <div className="grid gap-8 lg:grid-cols-[176px_minmax(0,1fr)]">
      <SettingsNav dirty={dirtySections} />

      <div className="flex min-w-0 flex-col gap-10 pb-4">
        {readOnly ? (
          <Callout tone="neutral" title="View only">
            Your account can see this project’s settings but not change them. An estimator or an
            admin can change them.
          </Callout>
        ) : null}

        <Section
          id="defaults"
          title="Takeoff defaults"
          description="How measured quantities become material quantities."
          status={unsaved('defaults')}
        >
          <div className="flex flex-col gap-5 p-4">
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
                hint="For pipe whose material has no rule under Hangers (or all pipe, when hangers are not spaced per material). Enter 0 to leave hangers out."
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
            <div className="border-t border-line pt-4">
              <Switch
                checked={draft.include_existing}
                onCheckedChange={(v) => set('include_existing', v)}
                disabled={readOnly}
                label="Include existing work in totals"
                description="Counts pipe and fittings marked existing on the drawings. Leave off when bidding new work only; the Takeoff tab can still show it."
              />
            </div>
          </div>
        </Section>

        <Section
          id="ai"
          title="AI assist"
          description="Reads what the drawing lines alone don’t explain."
          status={unsaved('ai')}
        >
          <div className="flex flex-col gap-4 p-4">
            <Switch
              checked={draft.use_llm && !llmUnavailable}
              onCheckedChange={(v) => set('use_llm', v)}
              disabled={llmUnavailable || readOnly}
              label="Use AI assist when analyzing drawings"
              description="While drawings are analyzed: reads the title block of scanned or unclear sheets, legends and fixture schedules the app can’t read on its own, and specification sections whose pipe material it can’t turn into rules. Pipe, fittings and labels are read without it. Applies the next time drawings are analyzed."
            />
            {llmUnavailable ? <AiAssistOff isAdmin={isAdmin} reason={llmReason} /> : null}
          </div>
        </Section>

        <Section
          id="materials"
          title="Materials"
          description={`Material${draft.show_pricing ? ', stick length and price' : ' and stick length'} by system and size. The first rule that matches, from the top, is used, so put specific rules above general ones.`}
          status={unsaved('materials')}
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
              variant="inline"
              title="No material rules"
              description="Save with no rules to use the standard materials."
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
                  setMaterials((rules) =>
                    rules.map((r, i) => (i === index ? { ...r, ...patch } : r)),
                  )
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

        <Section
          id="specs"
          title="Materials from specifications"
          description={
            'Read from the specification sheets in this project. A pipe’s own label (such as 4" S PVC) wins over these rules, and these win over Materials.'
          }
          status={savesRightAway}
        >
          <SpecMaterialsBody projectId={projectId} readOnly={readOnly} />
        </Section>

        <Section
          id="vertical"
          title="Vertical pipe"
          description="Risers are counted floor to floor from the riser marks on the plans (UP, DN, VTR) and these floor elevations. On a one-storey job the riser diagrams are read with the heights below."
          status={unsaved('vertical')}
        >
          <VerticalPipeSettings
            projectId={projectId}
            levels={draft.levels ?? []}
            typicalHeight={draft.typical_floor_height_ft ?? null}
            readOnly={readOnly}
            onLevels={(levels) => set('levels', levels)}
            onTypicalHeight={(v) => set('typical_floor_height_ft', v)}
          />
          <div className="border-t border-line">
            <SingleStoreyHeights
              value={draft.vertical_heights ?? null}
              readOnly={readOnly}
              onChange={(v) => set('vertical_heights', v)}
            />
          </div>
        </Section>

        <Section
          id="couplings"
          title="Couplings"
          description="Worked out per material from the pipe length and the fittings. Each coupling line in the takeoff shows how it was counted."
          status={unsaved('couplings')}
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
          id="hangers"
          title="Hangers"
          description="Counted per material and size from the pipe length. Each hanger line in the takeoff shows how it was counted."
          status={unsaved('hangers')}
        >
          <HangerSettings
            rules={draft.hanger_rules}
            belowSlab={Boolean(draft.hangers_below_slab)}
            fallbackFt={draft.hanger_spacing_ft}
            readOnly={readOnly}
            onRules={(rules) => set('hanger_rules', rules)}
            onBelowSlab={(v) => set('hangers_below_slab', v)}
          />
        </Section>

        <Section
          id="template"
          title="Excel template"
          description="Export straight into your company’s own Excel template. Each project keeps its own: upload it here or reuse one from another project, and its columns are matched to the takeoff automatically."
          status={savesRightAway}
        >
          <ExcelTemplateCard
            projectId={projectId}
            template={saved.export_template}
            readOnly={readOnly}
          />
        </Section>

        <Section
          id="pricing"
          title="Pricing"
          description="Optional. Prices aren’t part of the takeoff scope, so cost columns stay out of the takeoff and its exports unless you turn them on."
          status={unsaved('pricing')}
        >
          <div className="flex flex-col gap-5 p-4">
            <Switch
              checked={draft.show_pricing}
              onCheckedChange={(v) => set('show_pricing', v)}
              disabled={readOnly}
              label="Show prices and costs"
              description="Adds $ per foot to Materials, prices for fittings and fixtures, and cost columns to the takeoff and its exports."
            />
            {draft.show_pricing ? (
              <div className="duration-base animate-in fade-in-0">
                <UnitPrices
                  fittingCosts={draft.fitting_unit_cost}
                  fixtureCosts={draft.fixture_unit_cost}
                  onFittingChange={(costs) => set('fitting_unit_cost', costs)}
                  onFixtureChange={(costs) => set('fixture_unit_cost', costs)}
                  readOnly={readOnly}
                />
              </div>
            ) : null}
          </div>
        </Section>

        {dirty ? (
          <div
            role="region"
            aria-label="Unsaved changes"
            className="sticky bottom-4 z-20 flex flex-wrap items-center justify-between gap-4 rounded-md border border-line-strong bg-surface px-4 py-3 shadow-popover duration-base ease-out animate-in fade-in-0 slide-in-from-bottom-2"
          >
            <p className="flex items-center gap-2 text-sm text-ink">
              <span aria-hidden="true" className="size-2 rounded-full bg-warning" />
              {showErrors && hasErrors(errors)
                ? `Unsaved changes: ${pluralize(errorCount(errors), 'field needs', 'fields need')} fixing`
                : 'Unsaved changes'}
            </p>
            <div className="flex items-center gap-2">
              <Button onClick={onDiscard} disabled={save.isPending}>
                Discard
              </Button>
              <Button variant="primary" onClick={onSave} loading={save.isPending}>
                Save changes
                <span aria-hidden="true" className="ml-1 inline-flex">
                  <Kbd
                    combo="mod+s"
                    className="opacity-80 [&_kbd]:border-white/30 [&_kbd]:bg-white/10 [&_kbd]:text-white [&_kbd]:shadow-none"
                  />
                </span>
              </Button>
            </div>
          </div>
        ) : null}
      </div>

      <ConfirmDialog
        open={confirmReset}
        onOpenChange={setConfirmReset}
        title="Reset materials to the defaults?"
        description="This project’s material rules, stick lengths and prices are replaced with the standard set and saved right away."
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

// ------------------------------------------------------------------ pieces

function SavesRightAway() {
  return (
    <span className="inline-flex items-center gap-1 text-xs text-ink-subtle">
      <Check className="size-3.5 text-success" aria-hidden="true" />
      Saves automatically
    </span>
  );
}

function UnsavedMark() {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-warning-fg duration-fast animate-in fade-in-0">
      <span aria-hidden="true" className="size-1.5 rounded-full bg-warning" />
      Unsaved
    </span>
  );
}

/** Why AI assist is off: plain words for everyone, the server detail for admins. */
function AiAssistOff({ isAdmin, reason }: { isAdmin: boolean; reason: string | null | undefined }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <Callout tone="neutral" title="AI assist is off on this server">
      <p>
        {isAdmin
          ? 'It needs to be turned on where the server runs; the details below show what to change. Everything else works without it.'
          : 'Whoever runs the server can turn it on. Everything else works without it.'}
      </p>
      {isAdmin ? (
        <>
          <button
            type="button"
            aria-expanded={open}
            aria-controls={id}
            onClick={() => setOpen((o) => !o)}
            className="focus-ring -ml-1 mt-1 inline-flex items-center gap-1 rounded px-1 text-xs font-medium text-ink-muted hover:text-ink"
          >
            <ChevronRight
              aria-hidden="true"
              className={cn(
                'size-3.5 transition-transform duration-base motion-reduce:transition-none',
                open && 'rotate-90',
              )}
            />
            Details for whoever runs the server
          </button>
          <Collapse open={open} id={id}>
            <p className="pt-1 text-xs text-ink-subtle">{llmOffMessage(reason)}</p>
          </Collapse>
        </>
      ) : null}
    </Callout>
  );
}

function Section({
  id,
  title,
  description,
  status,
  actions,
  children,
}: {
  id: SectionKey;
  title: string;
  description: string;
  /** "Saves automatically", or "Unsaved" while the draft differs. */
  status?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const titleId = `${anchor(id)}-title`;
  return (
    <section
      id={anchor(id)}
      aria-labelledby={titleId}
      data-settings-section={id}
      className="flex scroll-mt-20 flex-col gap-3"
    >
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
        <div className="min-w-0 max-w-2xl">
          <div className="flex items-center gap-3">
            <h3 id={titleId} className="text-base font-semibold text-ink">
              {title}
            </h3>
            {status}
          </div>
          <p className="mt-0.5 text-sm text-ink-muted">{description}</p>
        </div>
        {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
      </div>
      <div className="min-w-0 rounded-md border border-line bg-surface">{children}</div>
    </section>
  );
}

/**
 * Where a section counts as "current": its top has scrolled above this line (px from the
 * viewport top). The sticky top bar plus scroll-mt-20 put a clicked section at 80px; the
 * extra 96px lets a section take over a little before it reaches the top.
 */
const SPY_LINE_PX = 80 + 96;
/** No scroll events for this long means a click-started scroll has settled. */
const SCROLL_SETTLE_MS = 150;

/** Sticky list of sections; follows the scroll and jumps to a section on click. */
function SettingsNav({ dirty }: { dirty: ReadonlySet<SectionKey> }) {
  const [active, setActive] = useState<SectionKey>('defaults');
  // A key the user just clicked: kept highlighted until the scroll it started settles, so the
  // last short sections (which can never reach the line) stay current after a click.
  const pendingKey = useRef<SectionKey | null>(null);
  const settleTimer = useRef<number | undefined>(undefined);

  useEffect(() => {
    const compute = () => {
      if (pendingKey.current) return;
      const doc = document.documentElement;
      if (window.scrollY > 0 && window.scrollY + window.innerHeight >= doc.scrollHeight - 2) {
        setActive(SECTIONS[SECTIONS.length - 1]!.key);
        return;
      }
      let current: SectionKey = SECTIONS[0]!.key;
      for (const s of SECTIONS) {
        const el = document.getElementById(anchor(s.key));
        if (el && el.getBoundingClientRect().top <= SPY_LINE_PX) current = s.key;
      }
      setActive(current);
    };

    let frame = 0;
    const onScroll = () => {
      if (pendingKey.current) {
        window.clearTimeout(settleTimer.current);
        settleTimer.current = window.setTimeout(() => {
          pendingKey.current = null;
        }, SCROLL_SETTLE_MS);
        return;
      }
      if (frame) return;
      frame = window.requestAnimationFrame(() => {
        frame = 0;
        compute();
      });
    };
    const onScrollEnd = () => {
      if (!pendingKey.current) return;
      window.clearTimeout(settleTimer.current);
      pendingKey.current = null;
    };

    compute();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('scrollend', onScrollEnd);
    window.addEventListener('resize', onScroll);
    return () => {
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('scrollend', onScrollEnd);
      window.removeEventListener('resize', onScroll);
      if (frame) window.cancelAnimationFrame(frame);
      window.clearTimeout(settleTimer.current);
    };
  }, []);

  const go = (key: SectionKey, instant = false) => {
    setActive(key);
    pendingKey.current = key;
    // Release the click if no scroll follows (the section is already in place).
    window.clearTimeout(settleTimer.current);
    settleTimer.current = window.setTimeout(() => {
      pendingKey.current = null;
    }, SCROLL_SETTLE_MS * 2);
    document.getElementById(anchor(key))?.scrollIntoView({
      behavior: instant || prefersReducedMotion() ? 'auto' : 'smooth',
      block: 'start',
    });
  };

  // A link to a section (⌘K "Excel template": #settings-template) opens the tab at it, with
  // keyboard focus on its title.
  const { hash } = useLocation();
  useEffect(() => {
    const key = SECTIONS.find((s) => hash === `#${anchor(s.key)}`)?.key;
    if (!key) return;
    go(key, true);
    const title = document.getElementById(`${anchor(key)}-title`);
    if (title) {
      title.tabIndex = -1;
      title.focus({ preventScroll: true });
    }
    // Sections above may still be loading (vertical pipe, specifications) and push it down:
    // keep it in place for a moment, until the user scrolls or types.
    const section = document.getElementById(anchor(key));
    const started = Date.now();
    let timer = 0;
    const stop = () => {
      window.clearTimeout(timer);
      if (pendingKey.current === key) pendingKey.current = null;
      for (const e of ['wheel', 'touchstart', 'keydown', 'pointerdown'] as const) {
        window.removeEventListener(e, stop, true);
      }
    };
    const hold = () => {
      if (!section?.isConnected || Date.now() - started > 2000) return stop();
      const top = section.getBoundingClientRect().top;
      const target = parseFloat(getComputedStyle(section).scrollMarginTop) || 0;
      if (Math.abs(top - target) > 4) {
        // Keeps the nav on this section (not "Pricing" at the foot of the page).
        pendingKey.current = key;
        section.scrollIntoView({ block: 'start' });
      }
      timer = window.setTimeout(hold, 100);
    };
    for (const e of ['wheel', 'touchstart', 'keydown', 'pointerdown'] as const) {
      window.addEventListener(e, stop, { capture: true, passive: true });
    }
    timer = window.setTimeout(hold, 100);
    return stop;
  }, [hash]);

  return (
    <nav aria-label="Settings sections" className="hidden lg:block">
      <ul className="sticky top-[calc(theme(spacing.topbar)+24px)] flex flex-col gap-0.5 border-l border-line">
        {SECTIONS.map((s) => {
          const current = active === s.key;
          return (
            <li key={s.key}>
              <a
                href={`#${anchor(s.key)}`}
                aria-current={current ? 'location' : undefined}
                onClick={(e) => {
                  e.preventDefault();
                  go(s.key);
                }}
                className={cn(
                  'focus-ring -ml-px flex items-center justify-between gap-2 border-l-2 py-1.5 pl-3 pr-2 text-sm transition-colors duration-fast',
                  current
                    ? 'border-accent font-medium text-ink'
                    : 'border-transparent text-ink-muted hover:border-line-strong hover:text-ink',
                )}
              >
                {s.nav}
                {dirty.has(s.key) ? (
                  <span
                    className="size-1.5 shrink-0 rounded-full bg-warning"
                    aria-label="Unsaved changes"
                  />
                ) : null}
              </a>
            </li>
          );
        })}
      </ul>
    </nav>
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

function SettingsSkeleton() {
  return (
    <div
      className="grid gap-8 lg:grid-cols-[176px_minmax(0,1fr)]"
      aria-busy="true"
      aria-label="Loading settings"
    >
      <div className="hidden flex-col gap-3 border-l border-line pl-3 lg:flex">
        {SECTIONS.map((s) => (
          <Skeleton key={s.key} className="h-4 w-28" />
        ))}
      </div>
      <div className="flex flex-col gap-10">
        {[140, 96, 280].map((height, i) => (
          <div key={i} className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <Skeleton className="h-5 w-40" />
              <Skeleton className="h-3.5 w-96 max-w-full" />
            </div>
            <Skeleton className="w-full rounded-md" style={{ height }} />
          </div>
        ))}
      </div>
    </div>
  );
}
