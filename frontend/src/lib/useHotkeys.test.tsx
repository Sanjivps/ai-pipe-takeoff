import { fireEvent, render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import {
  hotkeyParts,
  isEditableTarget,
  matchesHotkey,
  parseHotkey,
  parseHotkeyList,
  useHotkeys,
} from './useHotkeys';

const key = (init: KeyboardEventInit) => new KeyboardEvent('keydown', init);

describe('parsing and matching', () => {
  it('parses modifiers and aliases', () => {
    expect(parseHotkey('shift+mod+z')).toMatchObject({ key: 'z', shift: true, mod: true });
    expect(parseHotkey('esc').key).toBe('escape');
    expect(parseHotkey('+').key).toBe('+');
    expect(parseHotkey('mod+plus').key).toBe('+');
    expect(parseHotkeyList('delete, backspace').map((h) => h.key)).toEqual(['delete', 'backspace']);
  });

  it('maps mod to Cmd on macOS and Ctrl elsewhere', () => {
    const hk = parseHotkey('mod+z');
    expect(matchesHotkey(key({ key: 'z', metaKey: true }), hk, true)).toBe(true);
    expect(matchesHotkey(key({ key: 'z', ctrlKey: true }), hk, true)).toBe(false);
    expect(matchesHotkey(key({ key: 'z', ctrlKey: true }), hk, false)).toBe(true);
  });

  it('requires exact Shift for letters but not for punctuation', () => {
    expect(matchesHotkey(key({ key: 'Z', shiftKey: true }), parseHotkey('z'), false)).toBe(false);
    expect(matchesHotkey(key({ key: 'Z', shiftKey: true }), parseHotkey('shift+z'), false)).toBe(
      true,
    );
    expect(matchesHotkey(key({ key: '?', shiftKey: true }), parseHotkey('?'), false)).toBe(true);
    expect(matchesHotkey(key({ key: 'v', altKey: true }), parseHotkey('v'), false)).toBe(false);
  });

  it('renders platform labels', () => {
    expect(hotkeyParts('mod+z', true)).toEqual(['⌘', 'Z']);
    expect(hotkeyParts('shift+mod+z', false)).toEqual(['Ctrl', 'Shift', 'Z']);
    expect(hotkeyParts('f8', true)).toEqual(['F8']);
    expect(hotkeyParts('escape', false)).toEqual(['Esc']);
  });

  it('detects editable targets', () => {
    const input = document.createElement('input');
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    expect(isEditableTarget(input)).toBe(true);
    expect(isEditableTarget(checkbox)).toBe(false);
    expect(isEditableTarget(document.createElement('textarea'))).toBe(true);
    expect(isEditableTarget(document.createElement('div'))).toBe(false);
  });
});

function Harness({
  onV,
  onEsc,
  enabled = true,
}: {
  onV: () => void;
  onEsc: () => void;
  enabled?: boolean;
}) {
  useHotkeys({ v: onV, escape: onEsc }, { enabled });
  return <input aria-label="name" />;
}

describe('useHotkeys', () => {
  it('fires handlers from window keydown and ignores typing in inputs', () => {
    const onV = vi.fn();
    const onEsc = vi.fn();
    const { getByLabelText } = render(<Harness onV={onV} onEsc={onEsc} />);
    fireEvent.keyDown(window, { key: 'v' });
    expect(onV).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(getByLabelText('name'), { key: 'v' });
    expect(onV).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onEsc).toHaveBeenCalledTimes(1);
  });

  it('does nothing when disabled', () => {
    const onV = vi.fn();
    render(<Harness onV={onV} onEsc={vi.fn()} enabled={false} />);
    fireEvent.keyDown(window, { key: 'v' });
    expect(onV).not.toHaveBeenCalled();
  });
});
