/**
 * PLACEHOLDER — the projects feature engineer replaces this file.
 * Route: `/projects/:projectId` — the layout for the Sheets | Takeoff | Settings tabs.
 * It must render `<Outlet />` for the tab routes. Keep the named export `ProjectPage`.
 */
import { Outlet, useParams } from 'react-router-dom';

import { useProject } from '@/api/hooks';
import { isApiError } from '@/api/client';
import {
  ErrorPanel,
  NavTabs,
  NotFoundPage,
  PageContainer,
  PageHeader,
  useBreadcrumbs,
} from '@/components/layout';
import { Skeleton } from '@/components/ui';

export function ProjectPage() {
  const { projectId = '' } = useParams();
  const project = useProject(projectId);
  useBreadcrumbs([{ label: 'Projects', to: '/' }, { label: project.data?.name ?? 'Project' }]);

  if (project.error) {
    if (isApiError(project.error) && project.error.isNotFound) return <NotFoundPage />;
    return (
      <ErrorPanel
        title="Couldn’t load the project"
        error={project.error}
        onRetry={() => void project.refetch()}
      />
    );
  }

  return (
    <>
      <div className="border-b border-line bg-surface">
        <PageContainer className="pb-0">
          <PageHeader title={project.data?.name ?? <Skeleton className="h-8 w-64" />} />
          <NavTabs
            className="mt-4 border-b-0"
            aria-label="Project sections"
            items={[
              { to: 'sheets', label: 'Sheets' },
              { to: 'takeoff', label: 'Takeoff' },
              { to: 'settings', label: 'Settings' },
            ]}
          />
        </PageContainer>
      </div>
      <PageContainer>
        <Outlet />
      </PageContainer>
    </>
  );
}
