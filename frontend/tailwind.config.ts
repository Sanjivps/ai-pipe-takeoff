import type { Config } from 'tailwindcss';
import defaultTheme from 'tailwindcss/defaultTheme';
import animate from 'tailwindcss-animate';

/**
 * Design tokens. The specification is docs/design/DESIGN_SYSTEM.md; the values live as CSS
 * variables in src/index.css (RGB channels, so opacity modifiers work: `bg-accent/10`).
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
        scrim: token('scrim'),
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
          hover: token('line-hover'),
          control: token('control-border'),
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
        info: {
          DEFAULT: token('info'),
          subtle: token('info-subtle'),
          fg: token('info-fg'),
        },
        review: {
          DEFAULT: token('review'),
          edge: token('review-edge'),
          halo: token('review-halo'),
        },
        ring: token('ring'),
      },
      fontFamily: {
        // Self-hosted variable Inter (@fontsource-variable/inter, imported in main.tsx).
        sans: ['"Inter Variable"', 'Inter', ...defaultTheme.fontFamily.sans],
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', ...defaultTheme.fontFamily.mono],
      },
      // UI type scale (px): 11 / 12 / 13 / 14 / 16 / 18 / 20 / 24 / 30. Body text is 14.
      // Roles: 3xl page title, xl section title, lg card title, base body, sm dense UI,
      // xs labels and column headers, 2xs badges and key caps. 3xl is also the sign-in and
      // setup title; 4xl is reserved (unused in the product).
      fontSize: {
        '2xs': ['11px', { lineHeight: '16px' }],
        xs: ['12px', { lineHeight: '16px' }],
        sm: ['13px', { lineHeight: '20px' }],
        base: ['14px', { lineHeight: '20px' }],
        lg: ['16px', { lineHeight: '24px', letterSpacing: '-0.006em' }],
        xl: ['18px', { lineHeight: '28px', letterSpacing: '-0.01em' }],
        '2xl': ['20px', { lineHeight: '28px', letterSpacing: '-0.012em' }],
        '3xl': ['24px', { lineHeight: '32px', letterSpacing: '-0.015em' }],
        '4xl': ['30px', { lineHeight: '36px', letterSpacing: '-0.02em' }],
      },
      // Controls 6px, cards and panels 8px, dialogs and sheets 12px. Pills: rounded-full.
      borderRadius: {
        sm: 'var(--radius-xs)',
        DEFAULT: 'var(--radius-control)',
        md: 'var(--radius-card)',
        lg: 'var(--radius-dialog)',
        xl: '16px',
      },
      boxShadow: {
        xs: 'var(--shadow-xs)',
        sm: 'var(--shadow-sm)',
        popover: 'var(--shadow-popover)',
        dialog: 'var(--shadow-dialog)',
        toast: 'var(--shadow-popover)',
      },
      height: { topbar: '52px' },
      spacing: { topbar: '52px' },
      zIndex: {
        header: '30',
        overlay: '40',
        modal: '50',
        popover: '60',
        toast: '70',
        palette: '80',
      },
      // Motion tokens (DESIGN_SYSTEM.md, Motion). `duration-fast` etc. set both
      // transition-duration and (via tailwindcss-animate) animation-duration.
      transitionDuration: {
        DEFAULT: '120ms',
        instant: '0ms',
        fast: 'var(--duration-fast)',
        base: 'var(--duration-base)',
        slow: 'var(--duration-slow)',
        'exit-fast': 'var(--duration-exit-fast)',
        'exit-base': 'var(--duration-exit-base)',
        'exit-slow': 'var(--duration-exit-slow)',
      },
      transitionTimingFunction: {
        DEFAULT: 'var(--ease-standard)',
        out: 'var(--ease-out)',
        in: 'var(--ease-in)',
        standard: 'var(--ease-standard)',
      },
      keyframes: {
        indeterminate: {
          '0%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(250%)' },
        },
        'collapsible-down': {
          from: { height: '0', opacity: '0' },
          to: { height: 'var(--radix-collapsible-content-height)', opacity: '1' },
        },
        'collapsible-up': {
          from: { height: 'var(--radix-collapsible-content-height)', opacity: '1' },
          to: { height: '0', opacity: '0' },
        },
      },
      animation: {
        indeterminate: 'indeterminate 1.2s var(--ease-standard) infinite',
        'collapsible-down': 'collapsible-down var(--duration-base) var(--ease-out)',
        'collapsible-up': 'collapsible-up var(--duration-exit-base) var(--ease-in)',
      },
    },
  },
  plugins: [animate],
} satisfies Config;
