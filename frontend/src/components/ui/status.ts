import type { BadgeTone } from './Badge';

/**
 * The one status vocabulary (DESIGN_SYSTEM.md, Status). Each status has a fixed tone and
 * label so "Needs review" looks the same on every screen.
 */
export type Status =
  | 'detected'
  | 'needs_review'
  | 'reviewed'
  | 'verified'
  | 'unverified'
  | 'not_started'
  | 'to_review'
  | 'in_review'
  | 'queued'
  | 'analyzing'
  | 'ready'
  | 'approved'
  | 'changed'
  | 'stopped'
  | 'failed';

export interface StatusSpec {
  tone: BadgeTone;
  label: string;
  /** dot (default), check icon, spinner, or an outlined neutral badge. */
  mark?: 'dot' | 'check' | 'spinner' | 'outline';
}

export const STATUS_SPECS: Record<Status, StatusSpec> = {
  detected: { tone: 'neutral', label: 'Detected' },
  needs_review: { tone: 'warning', label: 'Needs review' },
  reviewed: { tone: 'success', label: 'Reviewed', mark: 'check' },
  verified: { tone: 'success', label: 'Verified' },
  unverified: { tone: 'neutral', label: 'Unverified', mark: 'outline' },
  not_started: { tone: 'neutral', label: 'Not started' },
  // Analyzed, no sheet reviewed yet. Neutral: warning is kept for "Changed since approval".
  to_review: { tone: 'neutral', label: 'To review' },
  in_review: { tone: 'neutral', label: 'In review' },
  queued: { tone: 'neutral', label: 'Waiting to start' },
  analyzing: { tone: 'info', label: 'Analyzing', mark: 'spinner' },
  ready: { tone: 'accent', label: 'Ready to approve' },
  approved: { tone: 'success', label: 'Approved', mark: 'check' },
  changed: { tone: 'warning', label: 'Changed since approval' },
  // Someone pressed Stop: neutral, it is not a product error.
  stopped: { tone: 'neutral', label: 'Stopped', mark: 'outline' },
  failed: { tone: 'danger', label: 'Failed' },
};
