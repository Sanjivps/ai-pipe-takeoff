import { useEffect, useState, type FormEvent } from 'react';

import { useUpdateProject } from '@/api/hooks';
import type { ProjectOut } from '@/api/types';
import { Button, Dialog, DialogContent, Field, Input } from '@/components/ui';

/** Rename a project or change its client from the projects list (`…` › Edit details…). */
export function EditProjectDialog({
  project,
  onOpenChange,
}: {
  /** The project to edit; null closes the dialog. */
  project: ProjectOut | null;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={project !== null} onOpenChange={onOpenChange}>
      {project ? (
        <EditProjectContent project={project} onClose={() => onOpenChange(false)} />
      ) : null}
    </Dialog>
  );
}

function EditProjectContent({ project, onClose }: { project: ProjectOut; onClose: () => void }) {
  const update = useUpdateProject(project.id);
  const [name, setName] = useState(project.name);
  const [client, setClient] = useState(project.client ?? '');
  const [showErrors, setShowErrors] = useState(false);

  useEffect(() => {
    setName(project.name);
    setClient(project.client ?? '');
  }, [project]);

  const nameError = !name.trim() ? 'Enter a project name.' : undefined;
  const dirty =
    name.trim() !== project.name || (client.trim() || null) !== (project.client || null);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (nameError) {
      setShowErrors(true);
      return;
    }
    if (!dirty) {
      onClose();
      return;
    }
    update.mutate({ name: name.trim(), client: client.trim() || null }, { onSuccess: onClose });
  };

  return (
    <DialogContent
      title="Edit project details"
      preventOutsideClose={update.isPending}
      footer={
        <>
          <Button onClick={onClose} disabled={update.isPending}>
            Cancel
          </Button>
          <Button
            type="submit"
            form="edit-project-form"
            variant="primary"
            loading={update.isPending}
          >
            Save changes
          </Button>
        </>
      }
    >
      <form id="edit-project-form" onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
        <Field label="Project name" required error={showErrors ? nameError : undefined}>
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={200}
            autoComplete="off"
            data-autofocus
          />
        </Field>
        <Field label="Client" hint="Optional. The general contractor or owner.">
          <Input
            value={client}
            onChange={(e) => setClient(e.target.value)}
            maxLength={200}
            autoComplete="off"
          />
        </Field>
      </form>
    </DialogContent>
  );
}
