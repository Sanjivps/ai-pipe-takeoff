import { useEffect, useState, type FormEvent } from 'react';

import { useUpdateSheet } from '@/api/hooks';
import type { SheetOut, SheetUpdate } from '@/api/types';
import { Button, Dialog, DialogContent, Field, Input, Select, toast } from '@/components/ui';
import { DISCIPLINE_LABELS, SHEET_TYPE_LABELS } from '@/lib/systems';

import { sheetLabel } from './sheetModel';

export interface EditSheetDialogProps {
  projectId: string;
  /** The sheet to edit; `null` closes the dialog. */
  sheet: SheetOut | null;
  onClose: () => void;
}

const options = (labels: Record<string, string>, current: string) => {
  const list = Object.entries(labels).map(([value, label]) => ({ value, label }));
  return labels[current] ? list : [...list, { value: current, label: current }];
};

/**
 * Correct what the title-block reader got wrong: sheet number, title, discipline and type.
 * Discipline and type decide which group the sheet is listed in.
 */
export function EditSheetDialog({ projectId, sheet, onClose }: EditSheetDialogProps) {
  const update = useUpdateSheet(projectId);
  const [number, setNumber] = useState('');
  const [title, setTitle] = useState('');
  const [discipline, setDiscipline] = useState('unknown');
  const [sheetType, setSheetType] = useState('other');

  useEffect(() => {
    if (!sheet) return;
    setNumber(sheet.sheet_number ?? '');
    setTitle(sheet.title ?? '');
    setDiscipline(sheet.discipline);
    setSheetType(sheet.sheet_type);
  }, [sheet]);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!sheet) return;
    // The API treats null as "unchanged", so blank text fields are simply not sent.
    const patch: SheetUpdate = {};
    if (number.trim() && number.trim() !== sheet.sheet_number) patch.sheet_number = number.trim();
    if (title.trim() && title.trim() !== sheet.title) patch.title = title.trim();
    if (discipline !== sheet.discipline) patch.discipline = discipline;
    if (sheetType !== sheet.sheet_type) patch.sheet_type = sheetType;
    if (Object.keys(patch).length === 0) {
      onClose();
      return;
    }
    update.mutate(
      { sheetId: sheet.id, patch },
      {
        onSuccess: (saved) => {
          toast.success('Sheet updated', sheetLabel(saved));
          onClose();
        },
      },
    );
  };

  return (
    <Dialog open={sheet !== null} onOpenChange={(open) => !open && !update.isPending && onClose()}>
      <DialogContent
        title={sheet ? `Edit sheet ${sheetLabel(sheet)}` : 'Edit sheet'}
        description="Discipline and type decide where the sheet is listed and whether it’s analyzed."
        preventOutsideClose={update.isPending}
        footer={
          <>
            <Button onClick={onClose} disabled={update.isPending}>
              Cancel
            </Button>
            <Button
              type="submit"
              form="edit-sheet-form"
              variant="primary"
              loading={update.isPending}
            >
              Save sheet
            </Button>
          </>
        }
      >
        <form id="edit-sheet-form" onSubmit={onSubmit} className="flex flex-col gap-4 pb-2">
          <div className="grid grid-cols-[140px_1fr] gap-3">
            <Field label="Sheet number">
              <Input
                value={number}
                onChange={(e) => setNumber(e.target.value)}
                placeholder="P1.0A"
                maxLength={40}
                autoComplete="off"
              />
            </Field>
            <Field label="Title">
              <Input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Plumbing floor plan"
                maxLength={200}
                autoComplete="off"
              />
            </Field>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Discipline">
              <Select
                value={discipline}
                onValueChange={setDiscipline}
                options={options(DISCIPLINE_LABELS, discipline)}
              />
            </Field>
            <Field label="Sheet type">
              <Select
                value={sheetType}
                onValueChange={setSheetType}
                options={options(SHEET_TYPE_LABELS, sheetType)}
              />
            </Field>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
