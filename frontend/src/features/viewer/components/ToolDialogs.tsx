/**
 * Dialogs that complete a canvas gesture:
 *  - Calibrate: two points were clicked; ask for the real distance and set the scale.
 *  - Count by example: a box was drawn around a symbol; ask what it is and find the rest.
 */
import { ScanSearch } from 'lucide-react';
import { useEffect, useId, useMemo, useState, type FormEvent } from 'react';

import { resolveApiUrl } from '@/api/client';
import type { BBox, SheetOut } from '@/api/types';
import {
  Button,
  Callout,
  Dialog,
  DialogContent,
  Field,
  Input,
  SegmentedControl,
  toast,
} from '@/components/ui';
import { distance } from '@/lib/geometry';
import { formatNumber, parseLength } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

import {
  calibrationPtsPerFt,
  describeScale,
  formatLengthFtIn,
  lengthFtAt,
  scaleAt,
  viewAt,
} from '../lib/measure';
import { calibrationCheck } from '../lib/calibrationCheck';
import { sheetToScreen } from '../lib/viewport';
import { displayTitle } from '../lib/text';
import { useViewerServices } from '../state/context';
import { EMPTY_DRAFT, useViewer } from '../state/store';
import { describeFindSimilar } from '../state/useEditor';
import { fixtureTypesOf } from '../vocabulary';
import { FixtureTypeSelect } from './fields';

// ------------------------------------------------------------------ calibrate

export function CalibrateDialog({ sheet }: { sheet: SheetOut }) {
  const { store, editor, controller } = useViewerServices();
  const points = useViewer((s) => s.calibration);
  const targetViewId = useViewer((s) => s.calibrateViewId);
  const [pending, setPending] = useState(false);
  const inputId = useId();
  const [text, setText] = useState('');
  const [touched, setTouched] = useState(false);
  const [scope, setScope] = useState<'sheet' | 'view'>('sheet');

  const view = useMemo(() => {
    if (!points) return null;
    const a = viewAt(sheet.views, points[0]);
    const b = viewAt(sheet.views, points[1]);
    if (!a || !b || a.id !== b.id) return null;
    // On a single-view sheet the view is the sheet, unless it was asked for by name.
    return sheet.views.length >= 2 || a.id === targetViewId ? a : null;
  }, [points, sheet.views, targetViewId]);

  useEffect(() => {
    if (points) {
      setText('');
      setTouched(false);
      setScope(view && view.id === targetViewId ? 'view' : 'sheet');
    }
  }, [points, view, targetViewId]);

  const feet = parseLength(text);
  const valid = feet != null && feet > 0;
  const ptsPerFt = points && valid ? calibrationPtsPerFt(points[0], points[1], feet) : null;
  const paperInches = points ? distance(points[0], points[1]) / 72 : 0;
  // What the line measures with the scale in use now, to compare with the dimension.
  const currentFt = points ? lengthFtAt(sheet, points) : null;
  const current = points ? scaleAt(sheet, points[0]).ptsPerFt : null;
  const check = calibrationCheck(ptsPerFt, current);
  const farOff = check?.kind === 'far';
  // Keep the line in sight while typing: the dialog sits on the side of the canvas away from it.
  const side = useMemo(() => {
    if (!points) return 'right';
    const mid: [number, number] = [
      (points[0][0] + points[1][0]) / 2,
      (points[0][1] + points[1][1]) / 2,
    ];
    const [x] = sheetToScreen(controller.viewport, mid);
    return x > controller.containerSize.width / 2 ? 'left' : 'right';
  }, [points, controller]);

  const close = (done: boolean) => {
    store.set({
      calibration: null,
      draft: EMPTY_DRAFT,
      ...(done ? { tool: 'select' as const } : {}),
    });
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (!points || !valid || !ptsPerFt || pending) return;
    const where = scope === 'view' && view ? `${displayTitle(view.title) || 'This view'}: ` : '';
    setPending(true);
    const ok = await editor.applyScale(
      sheet,
      {
        p1: points[0],
        p2: points[1],
        distance_ft: feet,
        view_id: scope === 'view' && view ? view.id : null,
      },
      {
        title: `Scale set to ${describeScale(ptsPerFt) ?? 'a custom scale'}`,
        description: `${where}Pipe lengths were recalculated.`,
      },
    );
    setPending(false);
    if (ok) close(true);
  };

  return (
    <Dialog open={Boolean(points)} onOpenChange={(open) => !open && close(false)}>
      <DialogContent
        size="sm"
        className={side === 'left' ? 'sm:mx-0 sm:ml-24 sm:mr-auto' : 'sm:mx-0 sm:ml-auto sm:mr-6'}
        title="Calibrate scale"
        description="Enter the real length of the line you drew, as dimensioned on the drawing."
        footer={
          <>
            <Button variant="secondary" onClick={() => close(false)}>
              Cancel
            </Button>
            <Button variant="primary" type="submit" form="sv-calibrate" loading={pending}>
              {farOff ? 'Set scale anyway' : 'Set scale'}
            </Button>
          </>
        }
      >
        <form id="sv-calibrate" onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
          <Field
            label="Real distance"
            id={inputId}
            error={touched && !valid ? "Enter a length like 10' or 12'-6\"." : undefined}
            hint={
              ptsPerFt
                ? `New scale: ${describeScale(ptsPerFt)}.${
                    currentFt != null
                      ? ` At the current scale this line measures ${formatLengthFtIn(currentFt)}.`
                      : ''
                  }`
                : `Your line is ${formatNumber(paperInches, { digits: 2 })}" on paper${
                    currentFt != null ? `, ${formatLengthFtIn(currentFt)} at the current scale` : ''
                  }.`
            }
          >
            <Input
              id={inputId}
              autoFocus
              placeholder={'e.g. 12\'-6"'}
              data-autofocus
              value={text}
              onChange={(e) => setText(e.target.value)}
              invalid={touched && !valid}
              autoComplete="off"
            />
          </Field>
          {/* Announced politely as it changes while typing. */}
          <div role="status" aria-live="polite" className="empty:hidden">
            {check ? (
              <Callout
                tone={check.kind === 'far' ? 'warning' : 'neutral'}
                title={check.text}
                className="px-3 py-2.5"
              >
                {check.kind === 'far'
                  ? `Check that ${feet != null ? formatLengthFtIn(feet) : text.trim()} is the dimension for the line you drew.`
                  : null}
              </Callout>
            ) : null}
          </div>
          {view ? (
            <div className="flex flex-col gap-1.5">
              <span className="text-sm font-medium text-ink">Apply to</span>
              <SegmentedControl
                aria-label="Apply the scale to"
                value={scope}
                onValueChange={setScope}
                fullWidth
                options={[
                  { value: 'sheet', label: 'Whole sheet' },
                  { value: 'view', label: 'This view only' },
                ]}
              />
              <p className="line-clamp-2 text-xs text-ink-subtle" title={view.title ?? undefined}>
                {scope === 'view'
                  ? `Only ${view.title ? displayTitle(view.title) : 'this view'} uses the new scale.`
                  : `Every view on the sheet uses the new scale, including ${view.title ? displayTitle(view.title) : 'this one'}.`}
              </p>
            </div>
          ) : null}
        </form>
      </DialogContent>
    </Dialog>
  );
}

// ------------------------------------------------------------------ count by example

function Preview({ sheet, box }: { sheet: SheetOut; box: BBox }) {
  const pad = Math.max(box[2] - box[0], box[3] - box[1]) * 0.15;
  const vb: BBox = [
    box[0] - pad,
    box[1] - pad,
    box[2] - box[0] + pad * 2,
    box[3] - box[1] + pad * 2,
  ];
  return (
    <svg
      viewBox={vb.join(' ')}
      className="size-28 shrink-0 rounded-md border border-line bg-surface"
      aria-label="The symbol you selected"
      role="img"
    >
      <image
        href={resolveApiUrl(sheet.image_url)}
        x={0}
        y={0}
        width={sheet.width}
        height={sheet.height}
        preserveAspectRatio="none"
      />
      <rect
        x={box[0]}
        y={box[1]}
        width={box[2] - box[0]}
        height={box[3] - box[1]}
        fill="none"
        stroke="rgb(var(--accent))"
        strokeWidth={1.5}
        vectorEffect="non-scaling-stroke"
        strokeDasharray="4 3"
      />
    </svg>
  );
}

export function ExampleDialog({ sheet }: { sheet: SheetOut }) {
  const { store } = useViewerServices();
  const box = useViewer((s) => s.exampleBox);
  const [pending, setPending] = useState(false);
  const close = () => store.set({ exampleBox: null });
  return (
    <Dialog open={Boolean(box)} onOpenChange={(open) => !open && !pending && close()}>
      {box ? (
        <ExampleForm
          key={box.join(',')}
          sheet={sheet}
          box={box}
          pending={pending}
          setPending={setPending}
          onClose={close}
        />
      ) : null}
    </Dialog>
  );
}

function ExampleForm({
  sheet,
  box,
  pending,
  setPending,
  onClose,
}: {
  sheet: SheetOut;
  box: BBox;
  pending: boolean;
  setPending: (pending: boolean) => void;
  onClose: () => void;
}) {
  const { store, editor, sheetId } = useViewerServices();
  const vocab = useVocabulary();
  const typeId = useId();
  const tagId = useId();
  const tagFor = (code: string | null) =>
    code ? (fixtureTypesOf(vocab).find((f) => f.code === code)?.tags[0] ?? '') : '';
  const [type, setType] = useState<string | null>(() => store.get().fixtureType);
  const [tag, setTag] = useState(() => tagFor(store.get().fixtureType));
  const [scope, setScope] = useState<'sheet' | 'project'>('sheet');

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!type) return;
    setPending(true);
    const result = await editor.findSimilar({ bbox: box, type, tag: tag.trim() || null, scope });
    setPending(false);
    if (!result) return;
    store.set({ fixtureType: type, exampleBox: null });
    const summary = describeFindSimilar(result, sheetId);
    if (summary.added === 0) {
      toast.info(summary.title, summary.description);
      return;
    }
    toast.success(summary.title, summary.description, {
      action: { label: 'Undo', onClick: () => void editor.undo() },
      duration: 8000,
    });
  };

  return (
    <DialogContent
      size="md"
      title="Count by example"
      description="Every symbol that matches this one is counted as the fixture type you choose."
      preventOutsideClose={pending}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={pending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            type="submit"
            form="sv-example"
            loading={pending}
            disabled={!type}
            leftIcon={<ScanSearch />}
          >
            Find matches
          </Button>
        </>
      }
    >
      <form id="sv-example" onSubmit={(e) => void submit(e)} className="flex gap-4">
        <div className="flex shrink-0 flex-col items-center gap-1.5">
          <Preview sheet={sheet} box={box} />
          <span className="text-xs text-ink-subtle">Your example</span>
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <Field label="Fixture type" id={typeId}>
            <FixtureTypeSelect
              id={typeId}
              value={type}
              onChange={(code) => {
                // Follow the type with its usual tag unless the user typed their own.
                if (!tag || tag === tagFor(type)) setTag(tagFor(code));
                setType(code);
              }}
            />
          </Field>
          <Field label="Tag" id={tagId} hint="Optional. As written on the plan, e.g. WC-1.">
            <Input
              id={tagId}
              size="sm"
              value={tag}
              onChange={(e) => setTag(e.target.value)}
              maxLength={24}
            />
          </Field>
          <div className="flex flex-col gap-1.5">
            <span className="text-sm font-medium text-ink">Search</span>
            <SegmentedControl
              aria-label="Where to search"
              value={scope}
              onValueChange={setScope}
              fullWidth
              size="sm"
              options={[
                { value: 'sheet', label: 'This sheet' },
                { value: 'project', label: 'All sheets' },
              ]}
            />
          </div>
        </div>
      </form>
    </DialogContent>
  );
}
