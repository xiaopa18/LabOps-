let currentApiEnv: 'prod' | 'demo' = 'prod';

export function setActiveApiEnv(env: 'prod' | 'demo') {
  currentApiEnv = env;
}

export function getActiveApiEnv(): 'prod' | 'demo' {
  return currentApiEnv;
}

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function apiRequest<T>(
  path: string,
  options: {
    method?: 'GET' | 'POST' | 'PUT' | 'DELETE';
    query?: Record<string, string | number | undefined | null>;
    body?: unknown;
    envOverride?: 'prod' | 'demo';
  } = {},
): Promise<T> {
  const {
    method = options.body !== undefined ? 'POST' : 'GET',
    query,
    body,
    envOverride,
  } = options;
  let url = `/api${path.startsWith('/') ? path : `/${path}`}`;
  if (query) {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) {
      if (v !== undefined && v !== null) {
        params.set(k, String(v));
      }
    }
    const qs = params.toString();
    if (qs) url += `?${qs}`;
  }

  const headers: Record<string, string> = {};
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  const effectiveEnv = envOverride ?? currentApiEnv;
  if (effectiveEnv === 'demo') {
    headers['X-LabOps-Env'] = 'demo';
  }

  const response = await fetch(url, {
    method,
    headers: Object.keys(headers).length ? headers : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  const contentType = response.headers.get('content-type') || '';
  if (!contentType.includes('application/json')) {
    throw new ApiError(response.status || 503, '本地工作区后端服务未连接。');
  }

  const data = await response.json();
  if (!response.ok) {
    throw new ApiError(response.status, data?.error || '请求本地工作区接口失败。');
  }
  return data as T;
}
