import { Upload } from 'lucide-react';
import { useId, useRef, useState, type DragEvent, type KeyboardEvent, type ReactNode } from 'react';

import { cn } from '@/lib/cn';
import { formatBytes } from '@/lib/format';

import { fileMatchesAccept } from './file-accept';

export interface FileRejection {
  file: File;
  reason: string;
}

export interface FileDropzoneProps {
  /** Called with the accepted files. */
  onFiles: (files: File[]) => void;
  /** Called with files that failed validation (wrong type / too large). */
  onReject?: (rejections: FileRejection[]) => void;
  /** Comma list of extensions and/or MIME types, e.g. ".pdf,application/pdf". */
  accept?: string;
  multiple?: boolean;
  /** Max size per file in bytes. */
  maxSizeBytes?: number;
  disabled?: boolean;
  title?: ReactNode;
  hint?: ReactNode;
  /** One-line layout for use inside toolbars/panels. */
  compact?: boolean;
  className?: string;
}

/**
 * Drag-and-drop or click to choose files. Keyboard: focus and press Enter/Space.
 * Validation happens here; the caller receives only accepted files.
 *
 * Type is fixed (title 14px semibold, hint 13px muted; compact: 13px medium over 12px): pass
 * plain text as `title` and `hint`, and set only the height or padding through `className`.
 */
export function FileDropzone({
  onFiles,
  onReject,
  accept,
  multiple = false,
  maxSizeBytes,
  disabled = false,
  title = 'Drop files here or click to browse',
  hint,
  compact = false,
  className,
}: FileDropzoneProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const depth = useRef(0);
  const titleId = useId();
  const hintId = useId();

  const handleFiles = (list: FileList | null) => {
    if (!list || disabled) return;
    const files = Array.from(list).slice(0, multiple ? undefined : 1);
    const accepted: File[] = [];
    const rejected: FileRejection[] = [];
    for (const file of files) {
      if (!fileMatchesAccept(file, accept)) {
        rejected.push({ file, reason: `${file.name} isn’t a supported file type.` });
      } else if (maxSizeBytes !== undefined && file.size > maxSizeBytes) {
        rejected.push({
          file,
          reason: `${file.name} is ${formatBytes(file.size)}; the limit is ${formatBytes(maxSizeBytes)}.`,
        });
      } else {
        accepted.push(file);
      }
    }
    if (rejected.length > 0) onReject?.(rejected);
    if (accepted.length > 0) onFiles(accepted);
  };

  const open = () => {
    if (!disabled) inputRef.current?.click();
  };

  const onDragEnter = (e: DragEvent) => {
    e.preventDefault();
    if (disabled) return;
    depth.current += 1;
    setDragging(true);
  };
  const onDragLeave = (e: DragEvent) => {
    e.preventDefault();
    depth.current = Math.max(0, depth.current - 1);
    if (depth.current === 0) setDragging(false);
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    depth.current = 0;
    setDragging(false);
    handleFiles(e.dataTransfer.files);
  };
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      open();
    }
  };

  // The file input sits beside the button, not inside it: an input nested in role=button is a
  // second interactive element (axe nested-interactive) and doubles what screen readers hear.
  return (
    <>
      <div
        role="button"
        tabIndex={disabled ? -1 : 0}
        aria-disabled={disabled || undefined}
        aria-labelledby={titleId}
        aria-describedby={hint ? hintId : undefined}
        onClick={open}
        onKeyDown={onKeyDown}
        onDragEnter={onDragEnter}
        onDragOver={(e) => e.preventDefault()}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        className={cn(
          'focus-ring flex cursor-pointer rounded-md border border-dashed text-center transition-colors duration-fast ease-standard',
          compact
            ? 'flex-row items-center gap-3 px-4 py-3 text-left'
            : 'flex-col items-center gap-2 px-6 py-10',
          dragging
            ? 'border-accent bg-accent-subtle'
            : 'border-line-strong bg-surface hover:border-ink-faint hover:bg-subtle',
          disabled && 'cursor-not-allowed opacity-60 hover:border-line-strong hover:bg-surface',
          className,
        )}
      >
        <span
          aria-hidden="true"
          className={cn(
            'flex shrink-0 items-center justify-center rounded-md border border-line bg-surface',
            dragging ? 'text-accent' : 'text-ink-subtle',
            compact ? 'size-8 [&_svg]:size-4' : 'size-10 [&_svg]:size-5',
          )}
        >
          <Upload />
        </span>
        {/* One type scale wherever it sits (drawing set, manual takeoff, Excel template): only
            the height changes with the context, through className. */}
        <span className={cn('flex flex-col', compact ? 'gap-0.5' : 'max-w-xl gap-1')}>
          <span
            id={titleId}
            className={cn('text-ink', compact ? 'text-sm font-medium' : 'text-base font-semibold')}
          >
            {dragging ? 'Drop to upload' : title}
          </span>
          {hint ? (
            <span
              id={hintId}
              className={cn(compact ? 'text-xs text-ink-subtle' : 'text-sm text-ink-muted')}
            >
              {hint}
            </span>
          ) : null}
        </span>
      </div>
      <input
        ref={inputRef}
        type="file"
        hidden
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        onChange={(e) => {
          handleFiles(e.target.files);
          // Allow choosing the same file again.
          e.target.value = '';
        }}
      />
    </>
  );
}
