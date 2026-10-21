import type { Config } from 'tailwindcss';
import defaultTheme from 'tailwindcss/defaultTheme';

/**
 * Design tokens. Semantic colors are CSS variables (RGB channels, defined in
 * src/index.css) so opacity modifiers work: `bg-accent/10`, `ring-accent/40`.
 * Prefer these semantic names over raw palette colors in feature code.
 */
const token = (name: string) => `rgb(var(--${name}) / <alpha-value>)`;

export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: token('canvas'),
        surface: token('surface'),
        subtle: token('subtle'),
        muted: token('muted'),
        ink: {
          DEFAULT: token('ink'),
          muted: token('ink-muted'),
          subtle: token('ink-subtle'),
          faint: token('ink-faint'),
          inverse: token('ink-inverse'),
        },
        line: {
          DEFAULT: token('line'),
          strong: token('line-strong'),
        },
        accent: {
          DEFAULT: token('accent'),
          hover: token('accent-hover'),
          active: token('accent-active'),
          subtle: token('accent-subtle'),
          muted: token('accent-muted'),
          fg: token('accent-fg'),
        },
        success: {
          DEFAULT: token('success'),
          subtle: token('success-subtle'),
          fg: token('success-fg'),
        },
        warning: {
          DEFAULT: token('warning'),
          subtle: token('warning-subtle'),
          fg: token('warning-fg'),
        },
        danger: {
          DEFAULT: token('danger'),
          hover: token('danger-hover'),
          subtle: token('danger-subtle'),
          fg: token('danger-fg'),
        },
      },
      fontFamily: {
        sans: ['Inter', 'InterVariable', ...defaultTheme.fontFamily.sans],
        mono: ['"JetBrains Mono"', ...defaultTheme.fontFamily.mono],
      },
      // UI type scale (px): 11 / 12 / 13 / 14 / 16 / 18 / 20 / 24 / 30. Body text is 14.
      fontSize: {
        '2xs': ['11px', { lineHeight: '16px' }],
        xs: ['12px', { lineHeight: '16px' }],
        sm: ['13px', { lineHeight: '20px' }],
        base: ['14px', { lineHeight: '20px' }],
        lg: ['16px', { lineHeight: '24px' }],
        xl: ['18px', { lineHeight: '28px' }],
        '2xl': ['20px', { lineHeight: '28px', letterSpacing: '-0.01em' }],
        '3xl': ['24px', { lineHeight: '32px', letterSpacing: '-0.015em' }],
        '4xl': ['30px', { lineHeight: '36px', letterSpacing: '-0.02em' }],
      },
      borderRadius: {
        sm: '3px',
        DEFAULT: '4px',
        md: '6px',
        lg: '8px',
      },
      boxShadow: {
        xs: '0 1px 2px 0 rgb(15 23 42 / 0.04)',
        sm: '0 1px 2px 0 rgb(15 23 42 / 0.06)',
        popover: '0 6px 16px -4px rgb(15 23 42 / 0.12), 0 2px 4px -2px rgb(15 23 42 / 0.06)',
        dialog: '0 20px 48px -12px rgb(15 23 42 / 0.25)',
      },
      height: { topbar: '48px' },
      spacing: { topbar: '48px' },
      zIndex: { overlay: '40', modal: '50', popover: '60', toast: '70' },
      keyframes: {
        'fade-in': { from: { opacity: '0' }, to: { opacity: '1' } },
        'fade-out': { from: { opacity: '1' }, to: { opacity: '0' } },
        'dialog-in': {
          from: { opacity: '0', transform: 'translate(-50%, -48%) scale(0.98)' },
          to: { opacity: '1', transform: 'translate(-50%, -50%) scale(1)' },
        },
        'pop-in': {
          from: { opacity: '0', transform: 'scale(0.97)' },
          to: { opacity: '1', transform: 'scale(1)' },
        },
        'toast-in': {
          from: { opacity: '0', transform: 'translateY(8px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        indeterminate: {
          '0%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(250%)' },
        },
      },
      animation: {
        'fade-in': 'fade-in 120ms ease-out',
        'fade-out': 'fade-out 100ms ease-in',
        'dialog-in': 'dialog-in 140ms cubic-bezier(0.2, 0, 0, 1)',
        'pop-in': 'pop-in 100ms ease-out',
        'toast-in': 'toast-in 160ms cubic-bezier(0.2, 0, 0, 1)',
        indeterminate: 'indeterminate 1.2s ease-in-out infinite',
      },
    },
  },
  plugins: [],
} satisfies Config;
