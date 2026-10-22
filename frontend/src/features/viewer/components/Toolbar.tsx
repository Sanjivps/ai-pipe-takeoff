/**
 * Left tool rail. Each tool shows its name and shortcut in a tooltip; the Count fixture and
 * Add fitting tools open a type picker the first time (and from the hint bar afterwards).
 */
import {
  CircleHelp,
  Hand,
  MousePointer2,
  Redo2,
  Ruler,
  RulerDimensionLine,
  ScanSearch,
  Spline,
  Toilet,
  Undo2,
} from 'lucide-react';
import type { ReactNode, SVGProps } from 'react';

import { useRegisterCommands } from '@/components/layout';
import { IconButton, Kbd, Popover, PopoverAnchor, PopoverContent } from '@/components/ui';
import { useVocabulary } from '@/lib/systems';

import { FittingGlyph } from '../canvas/symbols';
import { useViewerServices } from '../state/context';
import { useViewer, type Tool } from '../state/store';
import { useUndoSnapshot } from '../state/useEditor';
import { TOOLS, VIEW_ONLY_TOOLS } from '../tools';
import { fittingTypesOf, fixtureTypesOf } from '../vocabulary';
import { TypePicker } from './TypePicker';

/** A pipe elbow (lucide style): Add fitting. */
function ElbowIcon(props: SVGProps<SVGSVGElement>) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...props}
    >
      <path d="M5 21v-8a8 8 0 0 1 8-8h8" />
      <path d="M10 21v-8a3 3 0 0 1 3-3h8" />
      <path d="M3 21h9M21 3v9" />
    </svg>
  );
}

const ICONS: Record<Tool, ReactNode> = {
  select: <MousePointer2 />,
  pan: <Hand />,
  pipe: <Spline />,
  fixture: <Toilet />,
  fitting: <ElbowIcon />,
  example: <ScanSearch />,
  calibrate: <Ruler />,
  measure: <RulerDimensionLine />,
};

/** Extra ⌘K search words for each tool (its name is searched too). */
const TOOL_KEYWORDS: Record<Tool, string[]> = {
  select: ['select', 'pointer', 'arrow'],
  pan: ['pan', 'hand', 'move', 'drag'],
  pipe: ['draw', 'pipe', 'line', 'run', 'trace'],
  fixture: ['count', 'fixture', 'symbol'],
  fitting: ['fitting', 'elbow', 'tee', 'add'],
  example: ['count', 'example', 'similar', 'symbol', 'find'],
  calibrate: ['calibrate', 'scale', 'dimension', 'measure scale'],
  measure: ['measure', 'distance', 'length', 'ruler'],
};

/** Rail buttons: 36px targets with 20px icons at a 1.5 stroke. */
const RAIL_BUTTON = 'size-9 [&_svg]:size-5 [&_svg]:stroke-[1.5]';

/** Tool groups, separated by a divider: navigation, takeoff, scale. */
const GROUPS: readonly Tool[][] = [
  ['select', 'pan'],
  ['pipe', 'fixture', 'fitting', 'example'],
  ['calibrate', 'measure'],
];

export function FixtureTypePicker({ onPicked }: { onPicked?: () => void }) {
  const { store } = useViewerServices();
  const vocab = useVocabulary();
  const value = useViewer((s) => s.fixtureType);
  return (
    <TypePicker
      label="Fixture type"
      value={value}
      options={fixtureTypesOf(vocab).map((f) => ({
        code: f.code,
        name: f.name,
        hint: f.tags.slice(0, 2).join(', '),
      }))}
      onPick={(code) => {
        store.set({ fixtureType: code, tool: 'fixture', toolPicker: null });
        onPicked?.();
      }}
    />
  );
}

export function FittingTypePicker({ onPicked }: { onPicked?: () => void }) {
  const { store } = useViewerServices();
  const vocab = useVocabulary();
  const value = useViewer((s) => s.fittingType);
  return (
    <TypePicker
      label="Fitting type"
      value={value}
      options={fittingTypesOf(vocab).map((f) => ({
        code: f.code,
        name: f.name,
        icon: <FittingGlyph type={f.code} />,
      }))}
      onPick={(code) => {
        store.set({ fittingType: code, tool: 'fitting', toolPicker: null });
        onPicked?.();
      }}
    />
  );
}

export function Toolbar() {
  const { store, actions, editor, readOnly = false } = useViewerServices();
  const tool = useViewer((s) => s.tool);
  const picker = useViewer((s) => s.toolPicker);
  const undo = useUndoSnapshot(editor.undoStack);
  // ⌘K lists the tools this account can use ("Calibrate scale", "Draw pipe", …).
  useRegisterCommands(
    TOOLS.filter((t) => !readOnly || VIEW_ONLY_TOOLS.has(t.id)).map((t) => ({
      id: `tool-${t.id}`,
      label: t.name,
      group: 'Tools',
      icon: ICONS[t.id],
      shortcut: t.key,
      keywords: TOOL_KEYWORDS[t.id],
      run: () => actions.setTool(t.id),
    })),
    [readOnly, actions],
  );

  const button = (id: Tool) => {
    const info = TOOLS.find((t) => t.id === id)!;
    return (
      <IconButton
        key={id}
        label={info.name}
        icon={ICONS[id]}
        pressed={tool === id}
        className={RAIL_BUTTON}
        tooltipSide="right"
        shortcut={<Kbd>{info.key.toUpperCase()}</Kbd>}
        onClick={() => {
          if (id === tool && (id === 'fixture' || id === 'fitting')) {
            store.set({ toolPicker: picker ? null : id });
            return;
          }
          actions.setTool(id);
        }}
      />
    );
  };

  const withPicker = (id: 'fixture' | 'fitting') => (
    <Popover
      key={id}
      open={picker === id}
      onOpenChange={(open) => store.set({ toolPicker: open ? id : null })}
    >
      <PopoverAnchor asChild>
        <span className="flex">{button(id)}</span>
      </PopoverAnchor>
      <PopoverContent
        side="right"
        align="start"
        sideOffset={10}
        className="w-72"
        aria-label={id === 'fixture' ? 'Choose a fixture type' : 'Choose a fitting type'}
      >
        <p className="mb-2 text-sm font-medium text-ink">
          {id === 'fixture' ? 'Which fixture are you counting?' : 'Which fitting are you adding?'}
        </p>
        {id === 'fixture' ? <FixtureTypePicker /> : <FittingTypePicker />}
      </PopoverContent>
    </Popover>
  );

  return (
    <nav
      aria-label="Tools"
      className="flex w-[52px] shrink-0 flex-col items-center gap-1 border-r border-line bg-surface py-2"
    >
      {GROUPS.map((all) => (readOnly ? all.filter((t) => VIEW_ONLY_TOOLS.has(t)) : all))
        .filter((group) => group.length > 0)
        .map((group, gi) => (
          <div key={gi} className="flex flex-col items-center gap-1">
            {gi > 0 ? <span aria-hidden="true" className="my-1.5 h-px w-7 bg-line" /> : null}
            {group.map((id) =>
              id === 'fixture' || id === 'fitting' ? withPicker(id) : button(id),
            )}
          </div>
        ))}
      <div className="mt-auto flex flex-col items-center gap-1">
        {readOnly ? null : (
          <>
            <IconButton
              label={undo.undoLabel ? `Undo: ${undo.undoLabel}` : 'Undo'}
              icon={<Undo2 />}
              className={RAIL_BUTTON}
              tooltipSide="right"
              shortcut={<Kbd combo="mod+z" />}
              disabled={!undo.canUndo}
              onClick={() => void editor.undo()}
            />
            <IconButton
              label={undo.redoLabel ? `Redo: ${undo.redoLabel}` : 'Redo'}
              icon={<Redo2 />}
              className={RAIL_BUTTON}
              tooltipSide="right"
              shortcut={<Kbd combo="shift+mod+z" />}
              disabled={!undo.canRedo}
              onClick={() => void editor.redo()}
            />
            <span aria-hidden="true" className="my-1.5 h-px w-7 bg-line" />
          </>
        )}
        <IconButton
          label="Keyboard shortcuts"
          icon={<CircleHelp />}
          className={RAIL_BUTTON}
          tooltipSide="right"
          shortcut={<Kbd>?</Kbd>}
          onClick={() => store.set({ helpOpen: true })}
        />
      </div>
    </nav>
  );
}
