import { FileQuestion } from 'lucide-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';

import { buttonClasses } from '@/components/ui/button-styles';
import { EmptyState } from '@/components/ui/EmptyState';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import { useBreadcrumbs } from './breadcrumbs-context';
import { PageContainer } from './Page';

export interface NotFoundPageProps {
  /** Defaults to "Page not found". A project route can say "Project not found". */
  title?: string;
  description?: ReactNode;
}

/** Unknown URL (or a deleted project or sheet): say so, and offer the way back. */
export function NotFoundPage({
  title = 'Page not found',
  description = 'This page doesn’t exist. Check the address, or go back to your projects.',
}: NotFoundPageProps) {
  useBreadcrumbs([{ label: 'Not found' }]);
  useDocumentTitle(title);
  return (
    <PageContainer>
      <EmptyState
        className="pt-20"
        headingLevel={1}
        icon={<FileQuestion />}
        title={title}
        description={description}
        action={
          <Link to="/" className={buttonClasses({ variant: 'primary' })}>
            Go to projects
          </Link>
        }
      />
    </PageContainer>
  );
}
