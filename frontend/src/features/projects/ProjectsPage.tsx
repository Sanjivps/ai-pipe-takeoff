/**
 * PLACEHOLDER — the projects feature engineer replaces this file.
 * Route: `/`. Keep the named export `ProjectsPage` (routes import it lazily by name).
 */
import { ComingSoon, PageContainer, PageHeader, useBreadcrumbs } from '@/components/layout';

export function ProjectsPage() {
  useBreadcrumbs([{ label: 'Projects' }]);
  return (
    <PageContainer className="flex flex-col gap-6">
      <PageHeader title="Projects" />
      <ComingSoon
        title="Projects"
        description="Create a project and upload a drawing set to start a takeoff. Coming soon."
      />
    </PageContainer>
  );
}
