/** @typedef {{ key: string, label: string, enabled: boolean }} CatalogEntry */
/** @typedef {{ departments: CatalogEntry[], resources: CatalogEntry[] }} OrganizationCatalog */

const entries = (keys) => keys.map((key) => ({ key, label: key, enabled: true }));
const legacyCatalog = {
  departments: entries(["MKT", "ICE", "CAPEX"]),
  resources: entries(["MRD", "SP&A", "ICE Rebate", "Capex"]),
};

/** @param {OrganizationCatalog | null | undefined} catalog */
export function organizationCatalog(catalog) {
  return catalog ?? legacyCatalog;
}

/** Index both stable keys and display names once per workbook. */
export function catalogKeyIndex(catalog, group) {
  const index = new Map();
  for (const { key, label } of organizationCatalog(catalog)[group]) {
    index.set(key.toLowerCase(), key);
    index.set(label.toLowerCase(), key);
    if (group === "resources" && key === "SP&A") index.set("btl", key);
  }
  return index;
}

export function resolveCatalogKey(index, input) {
  const text = input.trim();
  return index.get(text.toLowerCase()) ?? text;
}

/**
 * @param {OrganizationCatalog | null | undefined} catalog
 * @param {"departments" | "resources"} group
 * @param {string[] | string | null} retainedKeys
 * @returns {CatalogEntry[]}
 */
export function catalogOptions(catalog, group, retainedKeys = []) {
  const values = typeof retainedKeys === "string" ? [retainedKeys] : retainedKeys ?? [];
  const retained = new Set(values.filter(Boolean));
  const result = [];
  for (const entry of organizationCatalog(catalog)[group]) {
    if (retained.delete(entry.key) || entry.enabled) result.push(entry);
  }
  for (const key of retained) result.push({ key, label: catalogLabel(catalog, group, key), enabled: false });
  return result;
}

/**
 * @param {OrganizationCatalog | null | undefined} catalog
 * @param {"departments" | "resources"} group
 * @param {string} key
 */
export function catalogLabel(catalog, group, key) {
  if (!key) return key;
  const normalized = group === "resources" && key.toUpperCase() === "BTL" ? "SP&A" : key.toUpperCase();
  return organizationCatalog(catalog)[group].find(entry => entry.key.toUpperCase() === normalized)?.label ?? key;
}
