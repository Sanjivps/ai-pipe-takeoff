import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { renderWithProviders } from '@/test/utils';

import {
  Badge,
  Button,
  Callout,
  Dialog,
  DialogContent,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  SelectionBar,
  StatTile,
  StatusBadge,
  Checkbox,
  ConfirmDialog,
  EmptyState,
  Field,
  FileDropzone,
  fileMatchesAccept,
  IconButton,
  Input,
  Kbd,
  NumberInput,
  ProgressBar,
  SegmentedControl,
  Switch,
  Table,
  TBody,
  TD,
  TH,
  THead,
  TR,
  toast,
} from './index';

describe('Button', () => {
  it('disables and marks busy while loading', async () => {
    const onClick = vi.fn();
    const { user } = renderWithProviders(
      <Button loading onClick={onClick}>
        Save
      </Button>,
    );
    const button = screen.getByRole('button', { name: 'Save' });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('aria-busy', 'true');
    await user.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it('defaults to type=button', () => {
    renderWithProviders(<Button>Go</Button>);
    expect(screen.getByRole('button', { name: 'Go' })).toHaveAttribute('type', 'button');
  });

  it('IconButton has an accessible name and pressed state', () => {
    renderWithProviders(<IconButton label="Select tool" icon={<svg />} pressed />);
    expect(screen.getByRole('button', { name: 'Select tool' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });
});

describe('Field + inputs', () => {
  it('wires label, hint and error to the control', () => {
    renderWithProviders(
      <Field label="Project name" hint="Shown on exports" error="Name is required" required>
        <Input />
      </Field>,
    );
    const input = screen.getByLabelText(/Project name/);
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toBeRequired();
    expect(input).toHaveAccessibleDescription('Name is required');
  });

  it('NumberInput commits parsed values on blur and Enter, clamps, and steps', async () => {
    function Harness({ onChange }: { onChange: (v: number | null) => void }) {
      const [value, setValue] = useState<number | null>(10);
      return (
        <Field label="Waste">
          <NumberInput
            value={value}
            min={0}
            max={50}
            suffix="%"
            onChange={(v) => {
              setValue(v);
              onChange(v);
            }}
          />
        </Field>
      );
    }
    const onChange = vi.fn();
    const { user } = renderWithProviders(<Harness onChange={onChange} />);
    const input = screen.getByLabelText('Waste');
    expect(input).toHaveValue('10');

    await user.clear(input);
    await user.type(input, '12 1/2{Enter}');
    expect(onChange).toHaveBeenLastCalledWith(12.5);
    expect(input).toHaveValue('12.5');

    await user.clear(input);
    await user.type(input, '80');
    await user.tab();
    expect(onChange).toHaveBeenLastCalledWith(50);

    await user.click(input);
    await user.keyboard('{ArrowDown}');
    expect(onChange).toHaveBeenLastCalledWith(49);

    await user.clear(input);
    await user.type(input, 'abc');
    await user.tab();
    expect(input).toHaveValue('49');
  });

  it('Checkbox and Switch report changes', async () => {
    const onCheck = vi.fn();
    const onSwitch = vi.fn();
    const { user } = renderWithProviders(
      <>
        <Checkbox checked={false} onCheckedChange={onCheck} label="Include sheet" />
        <Switch checked={false} onCheckedChange={onSwitch} label="Show existing pipe" />
      </>,
    );
    await user.click(screen.getByLabelText('Include sheet'));
    expect(onCheck).toHaveBeenCalledWith(true);
    await user.click(screen.getByRole('switch', { name: 'Show existing pipe' }));
    expect(onSwitch).toHaveBeenCalledWith(true);
  });

  it('Checkbox supports the mixed state', () => {
    renderWithProviders(
      <Checkbox checked={false} indeterminate onCheckedChange={() => {}} aria-label="All" />,
    );
    expect(screen.getByRole('checkbox', { name: 'All' })).toHaveAttribute('aria-checked', 'mixed');
  });
});

describe('SegmentedControl', () => {
  it('behaves as a radio group with arrow-key navigation', async () => {
    function Harness() {
      const [value, setValue] = useState<'ftin' | 'decimal'>('ftin');
      return (
        <SegmentedControl
          aria-label="Length format"
          value={value}
          onValueChange={setValue}
          options={[
            { value: 'ftin', label: `ft-in` },
            { value: 'decimal', label: 'Decimal' },
          ]}
        />
      );
    }
    const { user } = renderWithProviders(<Harness />);
    const ftin = screen.getByRole('radio', { name: 'ft-in' });
    expect(ftin).toHaveAttribute('aria-checked', 'true');
    await user.click(ftin);
    await user.keyboard('{ArrowRight}');
    const decimal = screen.getByRole('radio', { name: 'Decimal' });
    expect(decimal).toHaveAttribute('aria-checked', 'true');
    expect(decimal).toHaveFocus();
  });
});

describe('ConfirmDialog', () => {
  it('waits for async confirmation and closes on success', async () => {
    let resolve!: () => void;
    const onConfirm = vi.fn(() => new Promise<void>((r) => (resolve = r)));
    function Harness() {
      const [open, setOpen] = useState(true);
      return (
        <ConfirmDialog
          open={open}
          onOpenChange={setOpen}
          title="Delete project?"
          description="All sheets and takeoff items are removed."
          confirmLabel="Delete project"
          tone="danger"
          onConfirm={onConfirm}
        />
      );
    }
    const { user } = renderWithProviders(<Harness />);
    expect(screen.getByRole('dialog', { name: 'Delete project?' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Delete project' }));
    expect(onConfirm).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Delete project' })).toHaveAttribute(
      'aria-busy',
      'true',
    );
    await act(async () => {
      resolve();
      await Promise.resolve();
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('stays open when confirmation fails', async () => {
    const onOpenChange = vi.fn();
    const { user } = renderWithProviders(
      <ConfirmDialog
        open
        onOpenChange={onOpenChange}
        title="Re-analyze sheet?"
        confirmLabel="Re-analyze"
        onConfirm={() => Promise.reject(new Error('nope'))}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'Re-analyze' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Re-analyze' })).not.toBeDisabled(),
    );
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
  });
});

describe('Dialog focus return', () => {
  function DialogHarness() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <Button onClick={() => setOpen(true)}>New project</Button>
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogContent title="New project">
            <Field label="Project name">
              <Input />
            </Field>
          </DialogContent>
        </Dialog>
      </>
    );
  }

  it('returns focus to the button that opened a controlled dialog', async () => {
    const { user } = renderWithProviders(<DialogHarness />);
    const opener = screen.getByRole('button', { name: 'New project' });
    opener.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByLabelText('Project name')).toHaveFocus());
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
  });

  it('returns focus even when a field in the dialog focuses itself', async () => {
    function AutoFocusHarness() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <Button onClick={() => setOpen(true)}>Add user</Button>
          <Dialog open={open} onOpenChange={setOpen}>
            <DialogContent title="Add user">
              <Field label="Email">
                <Input autoFocus />
              </Field>
            </DialogContent>
          </Dialog>
        </>
      );
    }
    const { user } = renderWithProviders(<AutoFocusHarness />);
    const opener = screen.getByRole('button', { name: 'Add user' });
    opener.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByLabelText('Email')).toHaveFocus());
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
  });

  function ConfirmHarness() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <Button onClick={() => setOpen(true)}>Delete plan.pdf</Button>
        <ConfirmDialog
          open={open}
          onOpenChange={setOpen}
          title="Delete plan.pdf?"
          confirmLabel="Delete file"
          tone="danger"
          onConfirm={() => {}}
        />
      </>
    );
  }

  it('returns focus to the opener after a confirm closes with Escape', async () => {
    const { user } = renderWithProviders(<ConfirmHarness />);
    const opener = screen.getByRole('button', { name: 'Delete plan.pdf' });
    opener.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus());
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
  });

  it('returns focus to the opener after a confirm is cancelled', async () => {
    const { user } = renderWithProviders(<ConfirmHarness />);
    const opener = screen.getByRole('button', { name: 'Delete plan.pdf' });
    opener.focus();
    await user.keyboard('{Enter}');
    await user.click(await screen.findByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
  });

  it('returns focus to the menu button when a menu item opened the dialog', async () => {
    function MenuHarness() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button>File actions</Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem onSelect={() => setOpen(true)}>Rename…</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Dialog open={open} onOpenChange={setOpen}>
            <DialogContent title="Rename file">
              <Field label="File name">
                <Input />
              </Field>
            </DialogContent>
          </Dialog>
        </>
      );
    }
    const { user } = renderWithProviders(<MenuHarness />);
    const trigger = screen.getByRole('button', { name: 'File actions' });
    trigger.focus();
    await user.keyboard('{Enter}');
    const item = await screen.findByRole('menuitem', { name: 'Rename…' });
    await waitFor(() => expect(item).toHaveFocus());
    await user.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByLabelText('File name')).toHaveFocus());
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(trigger).toHaveFocus());
  });
});

describe('Tooltip after a menu', () => {
  it('does not bring up the trigger’s tooltip when Escape returns focus to it', async () => {
    const { user } = renderWithProviders(
      <>
        <button type="button">Before</button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton label="More actions" icon={<span />} />
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem>Rename…</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </>,
    );
    const trigger = screen.getByRole('button', { name: 'More actions' });
    // Keyboard focus shows the tooltip as usual.
    await user.tab();
    await user.tab();
    expect(trigger).toHaveFocus();
    expect(await screen.findByRole('tooltip')).toHaveTextContent('More actions');
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('menu')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(trigger).toHaveFocus());
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
    // Leaving and coming back shows it again.
    await user.tab({ shift: true });
    await user.tab();
    expect(await screen.findByRole('tooltip')).toHaveTextContent('More actions');
  });
});

describe('Toasts', () => {
  it('shows and dismisses toasts', async () => {
    const { user } = renderWithProviders(<div />);
    act(() => {
      toast.success('Takeoff exported', 'takeoff.xlsx');
      toast.error('Couldn’t add the drawing set', 'This file isn’t a PDF.');
    });
    expect(screen.getByText('Takeoff exported')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Couldn’t add the drawing set');
    await user.click(screen.getAllByRole('button', { name: 'Dismiss notification' })[0]!);
    expect(screen.queryByText('Takeoff exported')).not.toBeInTheDocument();
  });

  it('moves focus to the next toast, then back to where it was, when a focused toast goes', async () => {
    const { user } = renderWithProviders(<button type="button">Export to Excel</button>);
    const opener = screen.getByRole('button', { name: 'Export to Excel' });
    act(() => {
      toast.error('Couldn’t export the takeoff');
      toast.error('Couldn’t save the pipe');
    });
    opener.focus();
    await user.tab();
    const [first, second] = screen.getAllByRole('button', { name: 'Dismiss notification' });
    expect(first).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(second).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(opener).toHaveFocus();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('auto-dismisses after the duration', () => {
    vi.useFakeTimers();
    try {
      renderWithProviders(<div />);
      act(() => {
        toast({ title: 'Saved', duration: 1000 });
      });
      expect(screen.getByText('Saved')).toBeInTheDocument();
      act(() => {
        vi.advanceTimersByTime(1100);
      });
      expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('replaces a toast that reuses an id', () => {
    renderWithProviders(<div />);
    act(() => {
      toast({ id: 'upload', title: 'Uploading set.pdf', duration: Infinity });
      toast({ id: 'upload', title: 'Uploaded set.pdf', tone: 'success' });
    });
    expect(screen.queryByText('Uploading set.pdf')).not.toBeInTheDocument();
    expect(screen.getByText('Uploaded set.pdf')).toBeInTheDocument();
  });
});

describe('FileDropzone', () => {
  const pdf = new File(['%PDF'], 'set.pdf', { type: 'application/pdf' });
  const png = new File(['x'], 'photo.png', { type: 'image/png' });

  it('matches accept rules', () => {
    expect(fileMatchesAccept(pdf, '.pdf')).toBe(true);
    expect(fileMatchesAccept(new File(['x'], 'SET.PDF'), '.pdf')).toBe(true);
    expect(fileMatchesAccept(png, '.pdf,application/pdf')).toBe(false);
    expect(fileMatchesAccept(png, 'image/*')).toBe(true);
    expect(fileMatchesAccept(png, undefined)).toBe(true);
  });

  it('is one button named by its title, described by its hint, with no control inside', () => {
    renderWithProviders(
      <FileDropzone
        accept=".pdf"
        onFiles={() => {}}
        title="Drop drawing sets here"
        hint="PDF, up to 200 MB"
      />,
    );
    const zone = screen.getByRole('button', { name: 'Drop drawing sets here' });
    expect(zone).toHaveAccessibleDescription('PDF, up to 200 MB');
    expect(zone.querySelector('input, button, a')).toBeNull();
  });

  it('accepts dropped PDFs and rejects other files and oversize files', () => {
    const onFiles = vi.fn();
    const onReject = vi.fn();
    renderWithProviders(
      <FileDropzone
        accept=".pdf,application/pdf"
        multiple
        maxSizeBytes={3}
        onFiles={onFiles}
        onReject={onReject}
        title="Drop drawing sets here"
      />,
    );
    const zone = screen.getByRole('button', { name: /Drop drawing sets here/ });
    const big = new File(['%PDF-1.7 long'], 'big.pdf', { type: 'application/pdf' });
    const small = new File(['%P'], 'ok.pdf', { type: 'application/pdf' });
    fireEvent.drop(zone, { dataTransfer: { files: [small, png, big] } });
    expect(onFiles).toHaveBeenCalledWith([small]);
    expect(onReject).toHaveBeenCalledWith([
      expect.objectContaining({ file: png }),
      expect.objectContaining({ file: big, reason: expect.stringMatching(/limit/) as string }),
    ]);
  });

  it('accepts files from the picker', async () => {
    const onFiles = vi.fn();
    const { container, user } = renderWithProviders(
      <FileDropzone accept=".pdf" onFiles={onFiles} />,
    );
    const input = container.querySelector('input[type=file]') as HTMLInputElement;
    await user.upload(input, pdf);
    expect(onFiles).toHaveBeenCalledWith([pdf]);
  });
});

describe('display primitives', () => {
  it('renders badges, progress, empty states, kbd and tables accessibly', () => {
    renderWithProviders(
      <>
        <Badge tone="success" dot>
          Verified
        </Badge>
        <ProgressBar value={0.42} label="Analyzing set.pdf" />
        <ProgressBar value={null} label="Uploading" />
        <EmptyState title="No sheets yet" description="Upload a PDF to get started." />
        <Kbd combo="shift+z" />
        <Table>
          <THead>
            <tr>
              <TH>System</TH>
              <TH numeric sort="asc" onSort={() => {}}>
                Length
              </TH>
            </tr>
          </THead>
          <TBody zebra>
            <TR selected>
              <TD>Sanitary</TD>
              <TD numeric>120.5</TD>
            </TR>
          </TBody>
        </Table>
      </>,
    );
    expect(screen.getByText('Verified')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Analyzing set.pdf' })).toHaveAttribute(
      'aria-valuenow',
      '42',
    );
    expect(screen.getByRole('progressbar', { name: 'Uploading' })).not.toHaveAttribute(
      'aria-valuenow',
    );
    expect(screen.getByRole('heading', { name: 'No sheets yet' })).toBeInTheDocument();
    expect(screen.getByText('Z')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /Length/ })).toHaveAttribute(
      'aria-sort',
      'ascending',
    );
    expect(screen.getByRole('row', { selected: true })).toBeInTheDocument();
  });
});

describe('foundation additions', () => {
  it('StatusBadge uses the fixed label for each status', () => {
    renderWithProviders(
      <>
        <StatusBadge status="needs_review" />
        <StatusBadge status="changed" />
        <StatusBadge status="failed">Analysis failed</StatusBadge>
      </>,
    );
    expect(screen.getByText('Needs review')).toHaveAttribute('data-status', 'needs_review');
    expect(screen.getByText('Changed since approval')).toBeInTheDocument();
    expect(screen.getByText('Analysis failed')).toHaveAttribute('data-status', 'failed');
  });

  it('dialogs focus the first field, never the close button', async () => {
    renderWithProviders(
      <Dialog open>
        <DialogContent
          title="New project"
          footer={<Button variant="primary">Create project</Button>}
        >
          <Field label="Project name">
            <Input />
          </Field>
        </DialogContent>
      </Dialog>,
    );
    await waitFor(() => expect(screen.getByLabelText('Project name')).toHaveFocus());
  });

  it('a destructive confirm opens with focus on Cancel', async () => {
    renderWithProviders(
      <ConfirmDialog
        open
        onOpenChange={() => {}}
        title="Delete project?"
        confirmLabel="Delete project"
        tone="danger"
        onConfirm={() => {}}
      />,
    );
    await waitFor(() => expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus());
  });

  it('toast.undo offers Undo and runs it', async () => {
    const onUndo = vi.fn();
    const { user } = renderWithProviders(<div />);
    act(() => {
      toast.undo('Pipe deleted', onUndo);
    });
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(onUndo).toHaveBeenCalledOnce();
    expect(screen.queryByText('Pipe deleted')).not.toBeInTheDocument();
  });

  it('F8 focuses the newest toast’s action, which the toast names, and it waits 10 s', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const onUndo = vi.fn();
      const { user } = renderWithProviders(<button type="button">Actions for Kim</button>);
      screen.getByRole('button', { name: 'Actions for Kim' }).focus();
      act(() => {
        toast.success('Takeoff exported');
        toast.undo('User deactivated', onUndo, { description: 'Kim is signed out.' });
      });
      const status = screen.getAllByRole('status').at(-1)!;
      expect(status).toHaveTextContent('Press F8 to undo.');
      // The action sits on its own line under the description (not squeezing the text).
      const undo = screen.getByRole('button', { name: 'Undo' });
      expect(undo).toHaveAttribute('aria-keyshortcuts', 'F8');
      expect(undo.parentElement).toContainElement(screen.getByText('Kim is signed out.'));
      act(() => {
        vi.advanceTimersByTime(6500);
      });
      expect(screen.getByText('User deactivated')).toBeInTheDocument();
      await user.keyboard('{F8}');
      expect(undo).toHaveFocus();
      await user.keyboard('{Enter}');
      expect(onUndo).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
    }
  });

  it('keeps at most three toasts and keeps errors until dismissed', () => {
    vi.useFakeTimers();
    try {
      renderWithProviders(<div />);
      act(() => {
        toast.error('Upload failed');
        toast.success('One');
        toast.success('Two');
        toast.success('Three');
      });
      expect(screen.queryByText('Upload failed')).not.toBeInTheDocument();
      expect(screen.getAllByRole('status')).toHaveLength(3);
      act(() => {
        toast.clear();
        toast.error('Export failed');
        vi.advanceTimersByTime(60_000);
      });
      expect(screen.getByRole('alert')).toHaveTextContent('Export failed');
    } finally {
      vi.useRealTimers();
    }
  });

  it('SelectionBar shows the count and clears', async () => {
    const onClear = vi.fn();
    const { user } = renderWithProviders(
      <SelectionBar count={3} noun="items selected" onClear={onClear}>
        <Button size="sm">Delete</Button>
      </SelectionBar>,
    );
    expect(screen.getByRole('region', { name: 'Selection' })).toHaveTextContent('3 items selected');
    await user.click(screen.getByRole('button', { name: 'Clear' }));
    expect(onClear).toHaveBeenCalled();
  });

  it('Callout and StatTile render their content', () => {
    renderWithProviders(
      <>
        <Callout tone="warning" title="Scale not confirmed">
          Lengths may be off.
        </Callout>
        <dl>
          <StatTile label="Measured pipe" value="1,456" unit="LF" note="+94 LF existing" />
        </dl>
      </>,
    );
    expect(screen.getByText('Scale not confirmed')).toBeInTheDocument();
    expect(screen.getByText('Measured pipe')).toBeInTheDocument();
    expect(screen.getByText('1,456')).toBeInTheDocument();
  });

  it('StatTile puts a real space before the unit', () => {
    renderWithProviders(
      <dl>
        <StatTile label="Reviewed" value={1} format={String} unit="of 2" />
        <StatTile label="Measured pipe" value="1,456" unit="LF" />
      </dl>,
    );
    const values = screen.getAllByRole('definition');
    expect(values[0]?.textContent).toBe('1 of 2');
    expect(values[1]?.textContent).toBe('1,456 LF');
  });

  it('StatTile flashes a changed number or string, and never a JSX value', () => {
    let renders = 0;
    function Counted() {
      renders += 1;
      return <span>node</span>;
    }
    const { rerender } = renderWithProviders(
      <dl>
        <StatTile label="Sheets" value={3} format={String} />
        <StatTile label="Node" value={<Counted />} />
      </dl>,
    );
    const before = renders;
    rerender(
      <dl>
        <StatTile label="Sheets" value={4} format={String} />
        <StatTile label="Node" value={<Counted />} />
      </dl>,
    );
    const [sheets, node] = screen.getAllByRole('definition');
    expect(sheets?.querySelector('.flash-change')).not.toBeNull();
    expect(node?.querySelector('.flash-change')).toBeNull();
    // One render per rerender: a new JSX value does not remount or loop.
    expect(renders - before).toBe(1);
  });
});
