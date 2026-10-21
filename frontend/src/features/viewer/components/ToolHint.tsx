/**
 * Contextual instruction bar at the top of the canvas for the active tool, with the type in
 * use (Count fixture / Add fitting) and the system/size new pipes get (Draw pipe).
 */
import { X } from 'lucide-react';

import { ColorDot, IconButton, Popover, PopoverContent, PopoverTrigger } from '@/components/ui';
import { useVocabulary } from '@/lib/systems';

import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { TOOL_BY_ID } from '../tools';
import { fittingName, fixtureName } from '../vocabulary';
import { SizeSelect, SystemChips } from './fields';

function PipeDefaults() {
  const { store } = useViewerServices();
  const vocab = useVocabulary();
  const defaults = useViewer((s) => s.pipeDefaults);
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="focus-ring flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded border border-line px-2 py-0.5 text-xs font-medium text-ink hover:bg-muted"
        >
          <ColorDot color={vocab.systemColor(defaults.system)} />
          {vocab.systemName(defaults.system)}
          {defaults.size_in != null ? `, ${vocab.sizeLabel(defaults.size_in)}` : ''}
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-80" aria-label="New pipe settings">
        <p className="mb-2 text-sm font-medium text-ink">New pipes</p>
        <div className="flex flex-col gap-3">
          <SystemChips
            value={defaults.system}
            onChange={(system) => store.set({ pipeDefaults: { ...defaults, system } })}
          />
          <SizeSelect
            value={defaults.size_in}
            onChange={(size_in) => store.set({ pipeDefaults: { ...defaults, size_in } })}
          />
        </div>
      </PopoverContent>
    </Popover>
  );
}

export function ToolHint() {
  const { store, actions } = useViewerServices();
  const vocab = useVocabulary();
  const tool = useViewer((s) => s.tool);
  const fixtureType = useViewer((s) => s.fixtureType);
  const fittingType = useViewer((s) => s.fittingType);
  const { detail } = useViewerModel();
  if (tool === 'select' || tool === 'pan') return null;
  const counted =
    tool === 'fixture' && fixtureType
      ? detail.fixtures.filter((f) => f.type === fixtureType).length
      : null;
  const info = TOOL_BY_ID[tool];

  return (
    <div className="pointer-events-none absolute inset-x-0 top-3 z-10 flex justify-center px-16">
      <div
        role="status"
        className="pointer-events-auto flex max-w-2xl items-center gap-3 rounded-md border border-line bg-surface py-1.5 pl-3 pr-1.5 text-sm shadow-popover"
      >
        <span className="shrink-0 font-semibold text-ink">{info.name}</span>
        {tool === 'fixture' && fixtureType ? (
          <button
            type="button"
            className="focus-ring shrink-0 rounded border border-line px-2 py-0.5 text-xs font-medium text-ink hover:bg-muted"
            onClick={() => store.set({ toolPicker: 'fixture' })}
          >
            {fixtureName(vocab, fixtureType)}
          </button>
        ) : null}
        {counted != null ? (
          <span className="num shrink-0 text-xs text-ink-subtle" aria-live="polite">
            {counted} on this sheet
          </span>
        ) : null}
        {tool === 'fitting' && fittingType ? (
          <button
            type="button"
            className="focus-ring shrink-0 rounded border border-line px-2 py-0.5 text-xs font-medium text-ink hover:bg-muted"
            onClick={() => store.set({ toolPicker: 'fitting' })}
          >
            {fittingName(vocab, fittingType)}
          </button>
        ) : null}
        {tool === 'pipe' ? <PipeDefaults /> : null}
        <span className="min-w-0 text-ink-muted max-md:hidden">{info.hint}</span>
        <IconButton
          label="Done"
          tooltip="Back to Select (Esc)"
          icon={<X />}
          size="sm"
          onClick={() => actions.setTool('select')}
        />
      </div>
    </div>
  );
}
