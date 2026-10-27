/**
 * Bring the inspector's Scale section into view and focus it. Only the inspector's own list
 * scrolls (scrollIntoView would also move the full-screen workspace, which must stay put).
 */
import { prefersReducedMotion } from '@/lib/motion';

export const SCALE_SECTION_ID = 'viewer-sheet-scale';

/** True when the section is on screen to reveal (the sheet panel is the inspector). */
export function revealScaleSection(): boolean {
  const section = document.getElementById(SCALE_SECTION_ID);
  if (!section) return false;
  const list = section.parentElement;
  if (list) {
    const top =
      list.scrollTop + section.getBoundingClientRect().top - list.getBoundingClientRect().top;
    list.scrollTo?.({ top, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  }
  section.focus({ preventScroll: true });
  return true;
}
