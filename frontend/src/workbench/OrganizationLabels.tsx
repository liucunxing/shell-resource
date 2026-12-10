import { createContext, useContext, type ReactNode } from "react";
import { catalogLabel } from "./domain/organization-catalog.js";

export type CatalogEntry = { key: string; label: string; enabled: boolean };
export type OrganizationCatalog = { departments: CatalogEntry[]; resources: CatalogEntry[] };
const OrganizationContext = createContext<OrganizationCatalog | undefined>(undefined);

export function OrganizationProvider({ catalog, children }: {
  catalog?: OrganizationCatalog;
  children: ReactNode;
}) {
  return <OrganizationContext.Provider value={catalog}>{children}</OrganizationContext.Provider>;
}

export function organizationLabels(catalog?: OrganizationCatalog) {
  return {
    departmentName: (key?: string | null): string => key ? catalogLabel(catalog, "departments", key) : "",
    resourceName: (key?: string | null): string => key ? catalogLabel(catalog, "resources", key) : "",
  };
}

export function useOrganizationLabels() {
  return organizationLabels(useContext(OrganizationContext));
}
