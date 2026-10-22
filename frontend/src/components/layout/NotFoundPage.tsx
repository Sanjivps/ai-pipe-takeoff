import { FileQuestion } from 'lucide-react';
import { Link } from 'react-router-dom';

import { buttonClasses } from '@/components/ui/button-styles';
import { EmptyState } from '@/components/ui/EmptyState';

import { useBreadcrumbs } from './breadcrumbs-context';

export function NotFoundPage() {
  useBreadcrumbs([{ label: 'Page not found' }]);
  return (
    <EmptyState
      icon={<FileQuestion />}
      title="Page not found"
      description="The link may be out of date, or what it pointed to was deleted."
      action={
        <Link to="/" className={buttonClasses({ variant: 'primary' })}>
          Go to projects
        </Link>
      }
    />
  );
}
