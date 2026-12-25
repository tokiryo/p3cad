import { useGT } from "gt-react";

import {
  WorkspaceBreadcrumb,
  WorkspaceBreadcrumbItem,
  WorkspaceBreadcrumbSeparator,
  WorkspaceBreadcrumbText,
} from "../components/WorkspaceBreadcrumb";

export function CadBreadcrumb({ title }: { title: string }) {
  const gt = useGT();
  const name = title.replace(/\.(?:plasticity|step|stp|x_t|x_b|iges|igs|sat)$/i, "") || title;
  return (
    <WorkspaceBreadcrumb ariaLabel={gt`Thread breadcrumb`}>
      <WorkspaceBreadcrumbItem>
        <WorkspaceBreadcrumbText>p3cad</WorkspaceBreadcrumbText>
      </WorkspaceBreadcrumbItem>
      {name && (
        <>
          <WorkspaceBreadcrumbSeparator>
            <WorkspaceBreadcrumbText>/</WorkspaceBreadcrumbText>
          </WorkspaceBreadcrumbSeparator>
          <WorkspaceBreadcrumbItem current>
            <WorkspaceBreadcrumbText dir="auto" title={title}>
              {name}
            </WorkspaceBreadcrumbText>
          </WorkspaceBreadcrumbItem>
        </>
      )}
    </WorkspaceBreadcrumb>
  );
}
