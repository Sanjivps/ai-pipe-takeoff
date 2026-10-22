/**
 * Keyboard shortcuts.
 *
 *   useHotkeys({
 *     'mod+z': undo,                 // ⌘Z on macOS, Ctrl+Z elsewhere
 *     'shift+mod+z, mod+y': redo,    // comma = alternatives
 *     'delete, backspace': removeSelection,
 *     escape: clearSelection,
 *     '?': openShortcutHelp,
 *     v: () => setTool('select'),
 *   }, { enabled: !dialogOpen });
 *
 * Grammar: modifiers `mod` `ctrl` `meta`/`cmd` `alt`/`option` `shift`, joined with `+`, then a
 * key (`a`, `1`, `escape`/`esc`, `enter`, `space`, `delete`, `backspace`, `tab`, `up`/`down`/
 * `left`/`right`, `plus`, `minus`, or any single character such as `?`, `[`, `=`).
 * Letter keys require Shift to match exactly (`z` does not fire on Shift+Z); punctuation
 * ignores Shift, since `?` or `+` need it on most layouts.
 *
 * Handlers are read from a ref, so passing a new object every render is fine. By default
 * shortcuts don't fire while typing in inputs, textareas, selects or contenteditable.
 */
import { useEffect, useRef } from 'react';

export type HotkeyHandler = (event: KeyboardEvent) => void;

export interface HotkeyOptions {
  /** Default true. */
  enabled?: boolean;
  /** Fire even when focus is in a text field. Default false. */
  allowInInputs?: boolean;
  /** Call `preventDefault()` when a binding fires. Default true. */
  preventDefault?: boolean;
  /** Fire on auto-repeat while the key is held. Default true. */
  repeat?: boolean;
}

export interface ParsedHotkey {
  key: string;
  mod: boolean;
  ctrl: boolean;
  meta: boolean;
  alt: boolean;
  shift: boolean;
}

const KEY_ALIASES: Record<string, string> = {
  esc: 'escape',
  return: 'enter',
  space: ' ',
  spacebar: ' ',
  del: 'delete',
  up: 'arrowup',
  down: 'arrowdown',
  left: 'arrowleft',
  right: 'arrowright',
  plus: '+',
  minus: '-',
};

export const isMacPlatform = (): boolean =>
  typeof navigator !== 'undefined' &&
  /mac|iphone|ipad|ipod/i.test(navigator.platform || navigator.userAgent);

/** Parse one combo such as `shift+mod+z` (no commas). */
export function parseHotkey(combo: string): ParsedHotkey {
  const raw = combo.trim().toLowerCase();
  // A bare "+" is the plus key, not a separator.
  const parts =
    raw === '+'
      ? ['+']
      : raw
          .split('+')
          .map((p) => p.trim())
          .filter(Boolean);
  if (raw.endsWith('++')) parts.push('+');
  const parsed: ParsedHotkey = {
    key: '',
    mod: false,
    ctrl: false,
    meta: false,
    alt: false,
    shift: false,
  };
  for (const part of parts) {
    switch (part) {
      case 'mod':
        parsed.mod = true;
        break;
      case 'ctrl':
      case 'control':
        parsed.ctrl = true;
        break;
      case 'meta':
      case 'cmd':
      case 'command':
        parsed.meta = true;
        break;
      case 'alt':
      case 'option':
        parsed.alt = true;
        break;
      case 'shift':
        parsed.shift = true;
        break;
      default:
        parsed.key = KEY_ALIASES[part] ?? part;
    }
  }
  return parsed;
}

/** Whether a keyboard event matches a parsed combo. `isMac` decides what `mod` means. */
export function matchesHotkey(
  event: KeyboardEvent,
  hotkey: ParsedHotkey,
  isMac = isMacPlatform(),
): boolean {
  if (!hotkey.key) return false;
  const key = event.key.toLowerCase();
  if (key !== hotkey.key) return false;

  const wantMeta = hotkey.meta || (hotkey.mod && isMac);
  const wantCtrl = hotkey.ctrl || (hotkey.mod && !isMac);
  if (event.metaKey !== wantMeta || event.ctrlKey !== wantCtrl || event.altKey !== hotkey.alt) {
    return false;
  }
  // Single punctuation characters are produced with or without Shift depending on layout.
  const isPunctuation = hotkey.key.length === 1 && !/[a-z0-9 ]/.test(hotkey.key);
  if (!isPunctuation && event.shiftKey !== hotkey.shift) return false;
  if (isPunctuation && hotkey.shift && !event.shiftKey) return false;
  return true;
}

/** Split `'delete, backspace'` into alternatives (a literal `,` key is written `comma`). */
export function parseHotkeyList(spec: string): ParsedHotkey[] {
  return spec
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
    .map((s) => parseHotkey(s.replace(/\bcomma\b/g, ',')));
}

/** True when the event target is a place the user is typing. */
export function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (tag === 'INPUT') {
    const type = (target as HTMLInputElement).type;
    return !['checkbox', 'radio', 'button', 'submit', 'reset', 'range', 'color', 'file'].includes(
      type,
    );
  }
  return false;
}

const MAC_SYMBOLS: Record<string, string> = {
  mod: '⌘',
  meta: '⌘',
  ctrl: '⌃',
  alt: '⌥',
  shift: '⇧',
};
const KEY_LABELS: Record<string, string> = {
  escape: 'Esc',
  enter: 'Enter',
  ' ': 'Space',
  delete: 'Del',
  backspace: 'Backspace',
  arrowup: '↑',
  arrowdown: '↓',
  arrowleft: '←',
  arrowright: '→',
  tab: 'Tab',
};

/**
 * Human label for the first alternative of a combo: `mod+z` -> `⌘Z` (macOS) / `Ctrl+Z`.
 * Returns the parts so `<Kbd>` can render one cap per key.
 */
export function hotkeyParts(spec: string, isMac = isMacPlatform()): string[] {
  const first = parseHotkeyList(spec)[0];
  if (!first) return [];
  const mods: string[] = [];
  const add = (flag: boolean, name: keyof typeof MAC_SYMBOLS, pcLabel: string) => {
    if (flag) mods.push(isMac ? MAC_SYMBOLS[name]! : pcLabel);
  };
  add(first.ctrl || (first.mod && !isMac), 'ctrl', 'Ctrl');
  add(first.alt, 'alt', 'Alt');
  add(first.shift, 'shift', 'Shift');
  add(first.meta || (first.mod && isMac), 'meta', 'Win');
  const key =
    KEY_LABELS[first.key] ??
    // Single characters and function keys in capitals: "K", "F8".
    (first.key.length === 1 || /^f\d{1,2}$/.test(first.key) ? first.key.toUpperCase() : first.key);
  return [...mods, key];
}

/** Register global (window) keyboard shortcuts for the lifetime of the component. */
export function useHotkeys(
  bindings: Record<string, HotkeyHandler>,
  options: HotkeyOptions = {},
): void {
  const { enabled = true, allowInInputs = false, preventDefault = true, repeat = true } = options;
  const bindingsRef = useRef(bindings);
  useEffect(() => {
    bindingsRef.current = bindings;
  });

  useEffect(() => {
    if (!enabled) return;
    const isMac = isMacPlatform();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing) return;
      if (!repeat && event.repeat) return;
      if (!allowInInputs && isEditableTarget(event.target)) return;
      for (const [spec, handler] of Object.entries(bindingsRef.current)) {
        if (parseHotkeyList(spec).some((hk) => matchesHotkey(event, hk, isMac))) {
          if (preventDefault) event.preventDefault();
          handler(event);
          return;
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [enabled, allowInInputs, preventDefault, repeat]);
}
