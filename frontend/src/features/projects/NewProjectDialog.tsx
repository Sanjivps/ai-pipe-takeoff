import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';

import { useCreateProject } from '@/api/hooks';
import { Button, Dialog, DialogContent, Field, Input } from '@/components/ui';

export interface NewProjectDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/** Name (required) and client (optional); creating opens the new project's Sheets tab. */
export function NewProjectDialog({ open, onOpenChange }: NewProjectDialogProps) {
  const navigate = useNavigate();
  const create = useCreateProject();
  const [name, setName] = useState('');
  const [client, setClient] = useState('');
  const [showErrors, setShowErrors] = useState(false);

  const nameError = !name.trim() ? 'Enter a project name.' : undefined;

  const reset = () => {
    setName('');
    setClient('');
    setShowErrors(false);
    create.reset();
  };

  const close = () => {
    if (create.isPending) return;
    onOpenChange(false);
    reset();
  };

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (nameError) {
      setShowErrors(true);
      return;
    }
    create.mutate(
      { name: name.trim(), client: client.trim() || null },
      {
        onSuccess: (project) => {
          onOpenChange(false);
          reset();
          void navigate(`/projects/${project.id}/sheets`);
        },
      },
    );
  };

  return (
    <Dialog open={open} onOpenChange={(next) => (next ? onOpenChange(true) : close())}>
      <DialogContent
        title="New project"
        description="Name it after the job. You’ll add the drawing set next."
        preventOutsideClose={create.isPending}
        footer={
          <>
            <Button onClick={close} disabled={create.isPending}>
              Cancel
            </Button>
            <Button
              type="submit"
              form="new-project-form"
              variant="primary"
              loading={create.isPending}
            >
              Create project
            </Button>
          </>
        }
      >
        <form
          id="new-project-form"
          onSubmit={onSubmit}
          noValidate
          className="flex flex-col gap-4 pb-2"
        >
          <Field label="Project name" required error={showErrors ? nameError : undefined}>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Redwood Elementary renovation"
              maxLength={200}
              autoFocus
              autoComplete="off"
            />
          </Field>
          <Field label="Client" hint="Optional. The general contractor or owner.">
            <Input
              value={client}
              onChange={(e) => setClient(e.target.value)}
              placeholder="e.g. Acme Builders"
              maxLength={200}
              autoComplete="off"
            />
          </Field>
        </form>
      </DialogContent>
    </Dialog>
  );
}
