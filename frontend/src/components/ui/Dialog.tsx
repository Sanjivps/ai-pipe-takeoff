import * as DialogPrimitive from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import { useRef, type HTMLAttributes, type ReactNode, type RefObject } from 'react';

import { cn } from '@/lib/cn';

import { dialogMotion, drawerMotion, overlayMotion } from './motion-classes';
import { useReturnFocus } from './use-return-focus';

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
  /**
   * Custom initial focus. By default the dialog focuses an element marked `data-autofocus`,
   * else the first field in the body, else the last footer button (the primary action),
   * never the close button.
   */
  onOpenAutoFocus?: (event: Event) => void;
  /**
   * Runs before focus returns to the control that opened the dialog. Call
   * `event.preventDefault()` to focus something else instead.
   */
  onCloseAutoFocus?: (event: Event) => void;
}

const sizes = { sm: 'max-w-sm', md: 'max-w-md', lg: 'max-w-xl', xl: 'max-w-3xl' } as const;

const FIELD_SELECTOR = [
  'input:not([type=hidden]):not([disabled]):not([tabindex="-1"])',
  'textarea:not([disabled])',
  'select:not([disabled])',
  '[role=combobox]:not([disabled])',
].join(',');

/**
 * Initial focus for dialogs and drawers (DESIGN_SYSTEM.md, Dialogs): `[data-autofocus]`,
 * then the first field, then the last footer button, then the dialog itself.
 */
function focusInitial(root: HTMLElement | null, event: Event) {
  if (!root) return;
  const body = root.querySelector<HTMLElement>('[data-dialog-body]');
  const footer = root.querySelector<HTMLElement>('[data-dialog-footer]');
  const footerButtons = footer
    ? Array.from(footer.querySelectorAll<HTMLButtonElement>('button:not([disabled])'))
    : [];
  const target =
    root.querySelector<HTMLElement>('[data-autofocus]') ??
    body?.querySelector<HTMLElement>(FIELD_SELECTOR) ??
    footerButtons[footerButtons.length - 1] ??
    null;
  event.preventDefault();
  (target ?? root).focus({ preventScroll: true });
}

/**
 * Open: remember the opener, then focus the first field (or the caller's choice). Close:
 * return focus to the opener, since controlled dialogs have no Radix trigger to go back to.
 */
function useAutoFocus(
  ref: RefObject<HTMLDivElement | null>,
  onOpenAutoFocus: ((event: Event) => void) | undefined,
  onCloseAutoFocus: ((event: Event) => void) | undefined,
) {
  const returnFocus = useReturnFocus();
  return {
    onOpenAutoFocus: (event: Event) => {
      returnFocus.capture();
      if (onOpenAutoFocus) onOpenAutoFocus(event);
      else focusInitial(ref.current, event);
    },
    onCloseAutoFocus: (event: Event) => {
      onCloseAutoFocus?.(event);
      if (event.defaultPrevented) return;
      returnFocus.restore(event);
    },
  };
}

function CloseButton() {
  return (
    <DialogPrimitive.Close
      className="focus-ring -mr-2 -mt-1 flex size-8 shrink-0 items-center justify-center rounded text-ink-subtle transition-colors duration-fast hover:bg-muted hover:text-ink"
      aria-label="Close"
    >
      <X className="size-4" aria-hidden="true" />
    </DialogPrimitive.Close>
  );
}

function Header({
  title,
  description,
  hideClose,
}: {
  title: ReactNode;
  description?: ReactNode;
  hideClose: boolean;
}) {
  return (
    <div className="flex items-start justify-between gap-4 px-6 pb-1 pt-5">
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
      {hideClose ? null : <CloseButton />}
    </div>
  );
}

/**
 * Modal dialog: title, optional description, body and footer. Anchored near the top of the
 * viewport (12vh) so it never re-centers when validation text appears.
 */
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
  onCloseAutoFocus,
}: DialogContentProps) {
  const ref = useRef<HTMLDivElement>(null);
  const autoFocus = useAutoFocus(ref, onOpenAutoFocus, onCloseAutoFocus);
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay
        className={cn('fixed inset-0 z-overlay bg-scrim/30', overlayMotion)}
      />
      <DialogPrimitive.Content
        ref={ref}
        {...autoFocus}
        onPointerDownOutside={preventOutsideClose ? (e) => e.preventDefault() : undefined}
        onInteractOutside={preventOutsideClose ? (e) => e.preventDefault() : undefined}
        className={cn(
          'fixed inset-x-0 top-[max(16px,12vh)] z-modal mx-auto flex max-h-[calc(100dvh-max(16px,12vh)-24px)] w-[calc(100vw-32px)] flex-col',
          'rounded-lg border border-line bg-surface shadow-dialog focus:outline-none',
          dialogMotion,
          sizes[size],
          className,
        )}
        // Without a Description, opt out explicitly so Radix doesn't warn.
        {...(description ? {} : { 'aria-describedby': undefined })}
      >
        <Header title={title} description={description} hideClose={hideClose} />
        {children ? (
          <div data-dialog-body className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
            {children}
          </div>
        ) : (
          <div className="h-3" />
        )}
        {footer ? <DialogFooter>{footer}</DialogFooter> : null}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}

export function DialogFooter({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      data-dialog-footer
      className={cn(
        'flex shrink-0 items-center justify-end gap-2 rounded-b-lg border-t border-line bg-subtle px-6 py-3',
        className,
      )}
      {...rest}
    />
  );
}

// ------------------------------------------------------------------ drawer

export const Drawer = DialogPrimitive.Root;
export const DrawerTrigger = DialogPrimitive.Trigger;
export const DrawerClose = DialogPrimitive.Close;

export interface DrawerContentProps extends Omit<DialogContentProps, 'size'> {
  /** Panel width. Default 'md' (480px). */
  size?: 'sm' | 'md' | 'lg';
  /** Keep the page behind interactive and undimmed (default false: modal with scrim). */
  modal?: boolean;
}

const drawerSizes = { sm: 'max-w-[400px]', md: 'max-w-[480px]', lg: 'max-w-[640px]' } as const;

/**
 * Side panel from the right, for creating or editing in context while the page stays
 * visible behind it (DESIGN_SYSTEM.md: dialogs vs side panels). Slides 24px and fades.
 */
export function DrawerContent({
  title,
  description,
  children,
  footer,
  size = 'md',
  hideClose = false,
  preventOutsideClose = false,
  className,
  onOpenAutoFocus,
  onCloseAutoFocus,
}: DrawerContentProps) {
  const ref = useRef<HTMLDivElement>(null);
  const autoFocus = useAutoFocus(ref, onOpenAutoFocus, onCloseAutoFocus);
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay
        className={cn('fixed inset-0 z-overlay bg-scrim/20', overlayMotion)}
      />
      <DialogPrimitive.Content
        ref={ref}
        {...autoFocus}
        onPointerDownOutside={preventOutsideClose ? (e) => e.preventDefault() : undefined}
        onInteractOutside={preventOutsideClose ? (e) => e.preventDefault() : undefined}
        className={cn(
          'fixed inset-y-2 right-2 z-modal flex w-[calc(100vw-16px)] flex-col',
          'rounded-lg border border-line bg-surface shadow-dialog focus:outline-none',
          drawerMotion,
          drawerSizes[size],
          className,
        )}
        {...(description ? {} : { 'aria-describedby': undefined })}
      >
        <Header title={title} description={description} hideClose={hideClose} />
        <div data-dialog-body className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          {children}
        </div>
        {footer ? <DialogFooter>{footer}</DialogFooter> : null}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}
