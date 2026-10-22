/**
 * Enter/exit animation classes for Radix layers (tailwindcss-animate + Radix `data-state` /
 * `data-side`). Radix keeps a closing layer mounted until its exit animation ends. Durations
 * and easings are the motion tokens (DESIGN_SYSTEM.md, Motion); under reduced motion the
 * slide/zoom variables are zeroed in index.css, leaving a plain fade.
 */

/** Menus, popovers, select lists: fade + 4px slide from the trigger side + scale 0.97, 180 ms in, 120 ms out. */
export const floatingMotion =
  'data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-[0.97] data-[state=open]:duration-base data-[state=open]:ease-out ' +
  'data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-[0.97] data-[state=closed]:duration-exit-base data-[state=closed]:ease-in ' +
  'data-[side=bottom]:slide-in-from-top-1 data-[side=top]:slide-in-from-bottom-1 data-[side=left]:slide-in-from-right-1 data-[side=right]:slide-in-from-left-1';

/** Tooltips: quicker, smaller movement (120 ms in, 90 ms out). */
export const tooltipMotion =
  'data-[state=delayed-open]:animate-in data-[state=instant-open]:animate-in data-[state=delayed-open]:fade-in-0 data-[state=delayed-open]:zoom-in-[0.98] data-[state=delayed-open]:duration-fast data-[state=delayed-open]:ease-out ' +
  'data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:duration-exit-fast data-[state=closed]:ease-in ' +
  'data-[side=bottom]:slide-in-from-top-0.5 data-[side=top]:slide-in-from-bottom-0.5 data-[side=left]:slide-in-from-right-0.5 data-[side=right]:slide-in-from-left-0.5';

/** Dialog / drawer overlay: 180 ms fade in, 120 ms out. */
export const overlayMotion =
  'data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:duration-base data-[state=open]:ease-out ' +
  'data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:duration-exit-base data-[state=closed]:ease-in';

/** Dialog content: fade + scale 0.98 + 8px rise, 240 ms in, 160 ms out. */
export const dialogMotion =
  'data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-[0.98] data-[state=open]:slide-in-from-top-2 data-[state=open]:duration-slow data-[state=open]:ease-out ' +
  'data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-[0.98] data-[state=closed]:duration-exit-slow data-[state=closed]:ease-in';

/** Drawer (side panel) from the right: fade + 24px slide, 240 ms in, 160 ms out. */
export const drawerMotion =
  'data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:slide-in-from-right-6 data-[state=open]:duration-slow data-[state=open]:ease-out ' +
  'data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:slide-out-to-right-6 data-[state=closed]:duration-exit-slow data-[state=closed]:ease-in';

/** Inline content appearing (validation messages, banners): 120 ms fade + 2px drop. */
export const appearMotion = 'animate-in fade-in-0 slide-in-from-top-0.5 duration-fast ease-out';
