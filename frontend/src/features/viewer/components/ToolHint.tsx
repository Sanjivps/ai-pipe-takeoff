/**
 * Contextual instruction bar at the top of the canvas for the active tool, with the type in
 * use (Count fixture / Add fitting) and the system/size new pipes get (Draw pipe).
 */
import { ChevronDown } from 'lucide-react';

import { Button, ColorDot, Kbd, Popover, PopoverContent, PopoverTrigger } from '@/components/ui';
import { UNKNOWN_SYSTEM, useVocabulary } from '@/lib/systems';

import { useViewerModel, useViewerServices } from '../state/context';
import { useViewer } from '../state/store';
import { TOOL_BY_ID } from '../tools';
import { fittingName, fixtureName } from '../vocabulary';
import { SizeSelect, SystemChips } from './fields';

const CHIP =
  'focus-ring flex h-7 shrink-0 items-center gap-1.5 whitespace-nowrap rounded border border-line-strong bg-surface px-2 text-xs font-medium text-ink shadow-xs transition-colors duration-fast hover:border-line-hover hover:bg-subtle data-[state=open]:bg-muted';

function PipeDefaults() {
  const { store } = useViewerServices();
  const vocab = useVocabulary();
  const defaults = useViewer((s) => s.pipeDefaults);
  const unknown = defaults.system.toUpperCase() === UNKNOWN_SYSTEM;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={`New pipe: ${unknown ? 'no system' : vocab.systemName(defaults.system)}${defaults.size_in != null ? `, ${vocab.sizeLabel(defaults.size_in)}` : ''}. Change`}
          className={CHIP}
        >
          <ColorDot color={vocab.systemColor(defaults.system)} />
          {unknown ? 'Set system' : vocab.systemName(defaults.system)}
          {defaults.size_in != null ? (
            <span className="text-ink-muted">{vocab.sizeLabel(defaults.size_in)}</span>
          ) : null}
          <ChevronDown className="size-3.5 text-ink-subtle" aria-hidden="true" />
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-80" aria-label="New pipe settings">
        <p className="mb-1 text-sm font-medium text-ink">New pipe</p>
        <p className="mb-3 text-xs text-ink-subtle">
          Pipe you draw gets this system and size. You can change each one afterwards.
        </p>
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
  const info = tool === 'select' || tool === 'pan' ? null : TOOL_BY_ID[tool];
  // Only the tool and its instruction are announced; the chips, Done and its key cap are
  // controls, not part of the message. The region stays mounted so each change is read.
  const announcement = (
    <span role="status" className="sr-only">
      {info ? `${info.name}. ${info.hint}` : ''}
    </span>
  );
  if (!info) return <>{announcement}</>;
  const counted =
    tool === 'fixture' && fixtureType
      ? detail.fixtures.filter((f) => f.type === fixtureType).length
      : null;

  return (
    <>
      {announcement}
      <div className="pointer-events-none absolute inset-x-0 top-3 z-10 flex justify-center px-16">
        <div className="pointer-events-auto flex border border-line bg-surface/95 shadow-popover max-w-3xl items-center gap-3 rounded-md py-1.5 pl-3 pr-1.5 text-sm">
          <span aria-hidden="true" className="shrink-0 font-semibold text-ink">
            {info.name}
          </span>
          {tool === 'fixture' && fixtureType ? (
            <button
              type="button"
              className={CHIP}
              onClick={() => store.set({ toolPicker: 'fixture' })}
            >
              {fixtureName(vocab, fixtureType)}
              <ChevronDown className="size-3.5 text-ink-subtle" aria-hidden="true" />
            </button>
          ) : null}
          {counted != null ? (
            <span className="num shrink-0 text-xs text-ink-subtle" aria-live="polite">
              {counted} counted on this sheet
            </span>
          ) : null}
          {tool === 'fitting' && fittingType ? (
            <button
              type="button"
              className={CHIP}
              onClick={() => store.set({ toolPicker: 'fitting' })}
            >
              {fittingName(vocab, fittingType)}
              <ChevronDown className="size-3.5 text-ink-subtle" aria-hidden="true" />
            </button>
          ) : null}
          {tool === 'pipe' ? <PipeDefaults /> : null}
          <span
            aria-hidden="true"
            className="min-w-0 truncate text-ink-muted max-lg:hidden"
            title={info.hint}
          >
            {info.hint}
          </span>
          <Button
            size="sm"
            variant="ghost"
            title="Back to Select"
            aria-keyshortcuts="Escape"
            onClick={() => actions.setTool('select')}
          >
            Done
            <Kbd decorative className="ml-0.5">
              Esc
            </Kbd>
          </Button>
        </div>
      </div>
    </>
  );
}
