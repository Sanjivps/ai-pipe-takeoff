/**
 * Tool and shortcut metadata, shared by the toolbar, the tool hint bar and the shortcuts
 * dialog so names and keys never drift apart.
 */
import type { Tool } from './state/store';

export interface ToolInfo {
  id: Tool;
  name: string;
  /** Single-key shortcut (lower case). */
  key: string;
  /** One-line instruction shown while the tool is active. */
  hint: string;
}

export const TOOLS: readonly ToolInfo[] = [
  {
    id: 'select',
    name: 'Select',
    key: 'v',
    hint: 'Click an item to see it on the right. Shift-click or drag to select more.',
  },
  { id: 'pan', name: 'Pan', key: 'h', hint: 'Drag to move around the sheet.' },
  {
    id: 'pipe',
    name: 'Draw pipe',
    key: 'p',
    hint: 'Click to add points · Enter to finish · Shift for 45°',
  },
  {
    id: 'fixture',
    name: 'Count fixture',
    key: 'c',
    hint: 'Click each fixture symbol to count it.',
  },
  {
    id: 'fitting',
    name: 'Add fitting',
    key: 'f',
    hint: 'Click on a pipe to add a fitting. It takes the pipe’s system and size.',
  },
  {
    id: 'example',
    name: 'Count by example',
    key: 'e',
    hint: 'Drag a box around one symbol. Every matching symbol is found and counted.',
  },
  {
    id: 'calibrate',
    name: 'Calibrate scale',
    key: 'k',
    hint: 'Click both ends of a known dimension, then enter its real length.',
  },
  {
    id: 'measure',
    name: 'Measure',
    key: 'm',
    hint: 'Click points along a run · Enter to finish · Not saved',
  },
];

/** Tools that change nothing: all a view-only account gets. */
export const VIEW_ONLY_TOOLS: ReadonlySet<Tool> = new Set<Tool>(['select', 'pan', 'measure']);

export const TOOL_BY_ID: Record<Tool, ToolInfo> = Object.fromEntries(
  TOOLS.map((t) => [t.id, t]),
) as Record<Tool, ToolInfo>;

export interface ShortcutInfo {
  /** Hotkey spec rendered by <Kbd combo>, or literal keys joined by " / ". */
  combo: string;
  label: string;
}

export const SHORTCUT_GROUPS: readonly { title: string; items: readonly ShortcutInfo[] }[] = [
  {
    title: 'Review',
    items: [
      { combo: 'n', label: 'Next item to review' },
      { combo: 'shift+n', label: 'Previous item to review' },
      { combo: 'i', label: 'Edit the selection on the right (I again: back to the drawing)' },
      { combo: 'enter', label: 'Verify the selection and go to the next' },
      { combo: 'delete', label: 'Delete the selection' },
      { combo: 'mod+a', label: 'Select all visible items' },
      { combo: 'escape', label: 'Cancel, or clear the selection' },
    ],
  },
  {
    title: 'View',
    items: [
      { combo: '0', label: 'Fit sheet' },
      { combo: 'z', label: 'Zoom to the selection' },
      { combo: '+', label: 'Zoom in' },
      { combo: '-', label: 'Zoom out' },
      { combo: 'space', label: 'Hold to pan' },
      {
        combo: 'arrowup / arrowdown / arrowleft / arrowright',
        label: 'Pan the drawing (Shift for larger steps)',
      },
      { combo: 't', label: 'Show or hide the items table' },
      { combo: '[', label: 'Previous sheet' },
      { combo: ']', label: 'Next sheet' },
    ],
  },
  {
    title: 'Edit',
    items: [
      { combo: 'mod+z', label: 'Undo' },
      { combo: 'shift+mod+z', label: 'Redo' },
      { combo: 'backspace', label: 'Remove the last point while drawing' },
      { combo: '?', label: 'Show shortcuts' },
    ],
  },
];
