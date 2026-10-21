/**
 * Left tool rail. Each tool shows its name and shortcut in a tooltip; the Count fixture and
 * Add fitting tools open a type picker the first time (and from the hint bar afterwards).
 */
import {
  CircleDot,
  CircleHelp,
  Hand,
  MousePointer2,
  Redo2,
  Ruler,
  RulerDimensionLine,
  ScanSearch,
  Spline,
  SquarePlus,
  Undo2,
} from 'lucide-react';
import type { ReactNode } from 'react';

import { IconButton, Kbd, Popover, PopoverAnchor, PopoverContent } from '@/components/ui';
import { useVocabulary } from '@/lib/systems';

import { FittingGlyph } from '../canvas/symbols';
import { useViewerServices } from '../state/context';
import { useViewer, type Tool } from '../state/store';
import { useUndoSnapshot } from '../state/useEditor';
import { TOOLS, VIEW_ONLY_TOOLS } from '../tools';
import { fittingTypesOf, fixtureTypesOf } from '../vocabulary';
import { TypePicker } from './TypePicker';

const ICONS: Record<Tool, ReactNode> = {
  select: <MousePointer2 />,
  pan: <Hand />,
  pipe: <Spline />,
  fixture: <SquarePlus />,
  fitting: <CircleDot />,
  example: <ScanSearch />,
  calibrate: <RulerDimensionLine />,
  measure: <Ruler />,
};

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

  const button = (id: Tool) => {
    const info = TOOLS.find((t) => t.id === id)!;
    return (
      <IconButton
        key={id}
        label={info.name}
        icon={ICONS[id]}
        pressed={tool === id}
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
          {id === 'fixture' ? 'What are you counting?' : 'Which fitting?'}
        </p>
        {id === 'fixture' ? <FixtureTypePicker /> : <FittingTypePicker />}
      </PopoverContent>
    </Popover>
  );

  return (
    <nav
      aria-label="Tools"
      className="flex w-12 shrink-0 flex-col items-center gap-1 border-r border-line bg-surface py-2"
    >
      {GROUPS.map((all) => (readOnly ? all.filter((t) => VIEW_ONLY_TOOLS.has(t)) : all))
        .filter((group) => group.length > 0)
        .map((group, gi) => (
          <div key={gi} className="flex flex-col items-center gap-1">
            {gi > 0 ? <span aria-hidden="true" className="my-1 h-px w-6 bg-line" /> : null}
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
              tooltipSide="right"
              shortcut={<Kbd combo="mod+z" />}
              disabled={!undo.canUndo}
              onClick={() => void editor.undo()}
            />
            <IconButton
              label={undo.redoLabel ? `Redo: ${undo.redoLabel}` : 'Redo'}
              icon={<Redo2 />}
              tooltipSide="right"
              shortcut={<Kbd combo="shift+mod+z" />}
              disabled={!undo.canRedo}
              onClick={() => void editor.redo()}
            />
            <span aria-hidden="true" className="my-1 h-px w-6 bg-line" />
          </>
        )}
        <IconButton
          label="Keyboard shortcuts"
          icon={<CircleHelp />}
          tooltipSide="right"
          shortcut={<Kbd>?</Kbd>}
          onClick={() => store.set({ helpOpen: true })}
        />
      </div>
    </nav>
  );
}
