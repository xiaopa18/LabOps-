export interface ParsedRoute {
  view:
    | 'inbox'
    | 'draft-diff'
    | 'workspaces'
    | 'servers'
    | 'benchmarks'
    | 'algorithms'
    | 'versions'
    | 'version-diff'
    | 'datasets'
    | 'dataset'
    | 'runs'
    | 'run'
    | 'comparison'
    | 'reports'
    | 'report';
  parent: 'inbox' | 'workspaces' | 'servers' | 'algorithms' | 'datasets' | 'runs' | 'reports';
  id?: string;
  from?: string;
  to?: string;
  file?: string;
}

const VALID_PARENTS = new Set([
  'inbox',
  'workspaces',
  'servers',
  'algorithms',
  'datasets',
  'runs',
  'reports',
]);

function safeDecode(value?: string): string {
  try {
    return decodeURIComponent(value || '');
  } catch {
    return '';
  }
}

export function parseHashRoute(hash: string): ParsedRoute {
  const [pathPart, searchPart = ''] = hash.replace(/^#/, '').split('?');
  const segments = pathPart.split('/');
  const raw = segments[0] || '';
  const slug = segments[1] || '';
  const extra = segments.slice(2).join('/');

  const aliasMap: Record<string, string> = {
    compute: 'servers',
    library: 'algorithms',
    results: 'runs',
  };
  const base = aliasMap[raw] || raw;

  if (base === 'inbox' && slug && extra === 'diff') {
    const query = new URLSearchParams(searchPart);
    return {
      view: 'draft-diff',
      parent: 'inbox',
      id: safeDecode(slug),
      from: query.get('base') || '',
      file: query.get('file') || '',
    };
  }
  if (base === 'benchmarks') {
    return { view: 'benchmarks', parent: 'servers' };
  }
  if (base === 'runs' && slug === 'compare') {
    return { view: 'comparison', parent: 'runs', id: safeDecode(extra) };
  }
  if (base === 'runs' && slug) {
    return { view: 'run', parent: 'runs', id: safeDecode(slug) };
  }
  if (base === 'algorithms' && slug && extra === 'versions') {
    return { view: 'versions', parent: 'algorithms', id: safeDecode(slug) };
  }
  if (base === 'algorithms' && slug && extra === 'diff') {
    const query = new URLSearchParams(searchPart);
    return {
      view: 'version-diff',
      parent: 'algorithms',
      id: safeDecode(slug),
      from: query.get('base') || '',
      to: query.get('head') || '',
    };
  }
  if (base === 'datasets' && slug) {
    return { view: 'dataset', parent: 'datasets', id: safeDecode(slug) };
  }
  if (base === 'reports' && slug) {
    const fullSlug = extra ? `${slug}/${extra}` : slug;
    return { view: 'report', parent: 'reports', id: safeDecode(fullSlug) };
  }

  const home = (VALID_PARENTS.has(base) ? base : 'inbox') as ParsedRoute['parent'];
  return { view: home, parent: home };
}
