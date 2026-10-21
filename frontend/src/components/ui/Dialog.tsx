import * as DialogPrimitive from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import type { HTMLAttributes, ReactNode } from 'react';

import { cn } from '@/lib/cn';

export const Dialog = DialogPrimitive.Root;
export const DialogTrigger = DialogPrimitive.Trigger;
export const DialogClose = DialogPrimitive.Close;

export interface DialogContentProps {
  /** Required for accessibility; rendered as the heading. */
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  /** Buttons row, right-aligned. Put the primary action last. */
  footer?: ReactNode;
  size?: 'sm' | 'md' | 'lg' | 'xl';
  /** Hide the corner close button (Escape still closes unless prevented). */
  hideClose?: boolean;
  /** Prevent closing on outside click (e.g. while a form is dirty or saving). */
  preventOutsideClose?: boolean;
  className?: string;
  /** Element to focus when the dialog opens; defaults to the first focusable element. */
  onOpenAutoFocus?: (event: Event) => void;
}

const sizes = { sm: 'max-w-sm', md: 'max-w-md', lg: 'max-w-xl', xl: 'max-w-3xl' } as const;

/** Modal dialog with title, optional description, body and footer. */
export function DialogContent({
  title,
  description,
  children,
  footer,
  size = 'md',
  hideClose = false,
  preventOutsideClose = false,
  className,
  onOpenAutoFocus,
}: DialogContentProps) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="fixed inset-0 z-overlay bg-ink/30 data-[state=open]:animate-fade-in" />
      <DialogPrimitive.Content
        onOpenAutoFocus={onOpenAutoFocus}
        onPointerDownOutside={preventOutsideClose ? (e) => e.preventDefault() : undefined}
        onInteractOutside={preventOutsideClose ? (e) => e.preventDefault() : undefined}
        className={cn(
          'fixed left-1/2 top-1/2 z-modal flex max-h-[calc(100dvh-48px)] w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 flex-col',
          'rounded-md border border-line bg-surface shadow-dialog focus:outline-none data-[state=open]:animate-dialog-in',
          sizes[size],
          className,
        )}
        // Without a Description, opt out explicitly so Radix doesn't warn.
        {...(description ? {} : { 'aria-describedby': undefined })}
      >
        <div className="flex items-start justify-between gap-4 px-5 pb-2 pt-4">
          <div className="min-w-0">
            <DialogPrimitive.Title className="text-lg font-semibold text-ink">
              {title}
            </DialogPrimitive.Title>
            {description ? (
              <DialogPrimitive.Description className="mt-1 text-sm text-ink-muted">
                {description}
              </DialogPrimitive.Description>
            ) : null}
          </div>
          {hideClose ? null : (
            <DialogPrimitive.Close
              className="focus-ring -mr-1.5 -mt-0.5 flex size-7 shrink-0 items-center justify-center rounded text-ink-subtle hover:bg-muted hover:text-ink"
              aria-label="Close"
            >
              <X className="size-4" aria-hidden="true" />
            </DialogPrimitive.Close>
          )}
        </div>
        {children ? (
          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-3">{children}</div>
        ) : null}
        {footer ? <DialogFooter>{footer}</DialogFooter> : null}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}

export function DialogFooter({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        'flex items-center justify-end gap-2 border-t border-line px-5 py-3',
        className,
      )}
      {...rest}
    />
  );
}
