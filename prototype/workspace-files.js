(function () {
  async function workspaceRequest(endpoint = '', options = {}) {
    const { query, body } = options;
    const path = '/api/workspace' + (endpoint ? '/' + endpoint : '') + (query ? '?' + new URLSearchParams(query) : '');
    const response = await fetch(path, body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
    });
    if (!response.headers.get('content-type')?.includes('application/json')) throw Error('本地工作区服务未连接。');
    const result = await response.json();
    if (!response.ok) {
      const error = Error(result.error || '无法读取本地工作区。');
      error.status = response.status;
      throw error;
    }
    return result;
  }

  window.LAB_WORKSPACE_FILES = { workspaceRequest };
}());
