import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react';

import { buttonClasses, type ButtonSize, type ButtonVariant } from './button-styles';
import { Spinner } from './Spinner';
import { Tooltip } from './Tooltip';

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children'> {
  /** Accessible name; also shown as the tooltip unless `tooltip={false}`. */
  label: string;
  icon: ReactNode;
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  /** `true` (default) shows `label` as the tooltip, `false` hides it, a node replaces it. */
  tooltip?: ReactNode;
  tooltipSide?: 'top' | 'right' | 'bottom' | 'left';
  /** Shortcut hint shown in the tooltip. */
  shortcut?: ReactNode;
  /** Toggle state for tool buttons (sets aria-pressed and the active style). */
  pressed?: boolean;
}

/** Square icon-only button with a required accessible label. */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  {
    label,
    icon,
    variant = 'ghost',
    size = 'md',
    loading = false,
    tooltip = true,
    tooltipSide = 'top',
    shortcut,
    pressed,
    disabled,
    className,
    type = 'button',
    ...rest
  },
  ref,
) {
  const button = (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      aria-pressed={pressed}
      aria-busy={loading || undefined}
      disabled={disabled || loading}
      className={buttonClasses({
        variant,
        size,
        iconOnly: true,
        className: [
          pressed
            ? 'bg-accent-subtle text-accent-fg hover:bg-accent-subtle hover:text-accent-fg'
            : '',
          className ?? '',
        ].join(' '),
      })}
      {...rest}
    >
      {loading ? <Spinner size="xs" /> : icon}
    </button>
  );
  if (tooltip === false) return button;
  return (
    <Tooltip content={tooltip === true ? label : tooltip} side={tooltipSide} shortcut={shortcut}>
      {button}
    </Tooltip>
  );
});
