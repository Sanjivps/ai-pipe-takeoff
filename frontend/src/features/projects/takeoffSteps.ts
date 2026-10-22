/**
 * The three steps of a takeoff, worded once for every first-run screen (the projects list
 * before any project exists, and an empty project's Sheets tab): Add drawings → Review
 * sheets → Approve and export.
 */
import { ListChecks, ScanSearch, Upload, type LucideIcon } from 'lucide-react';

export interface TakeoffStep {
  icon: LucideIcon;
  title: string;
  text: string;
}

export const TAKEOFF_STEPS: readonly TakeoffStep[] = [
  {
    icon: Upload,
    title: 'Add drawings',
    text: 'Upload the plumbing and mechanical set as PDF, DXF or DWG. Each page becomes a sheet, and pipe, fittings and fixtures are found for you.',
  },
  {
    icon: ScanSearch,
    title: 'Review sheets',
    text: 'Check what was found against each drawing, fix what’s off, then mark the sheet reviewed.',
  },
  {
    icon: ListChecks,
    title: 'Approve and export',
    text: 'Approve the takeoff, then export it to Excel, CSV or a marked-up PDF.',
  },
];
