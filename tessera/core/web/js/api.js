/* Transport. Every call carries the session token minted at server start, so a
   page on another origin cannot drive this app even though it listens on a
   predictable port. */
const API = (() => {
  const token = document.querySelector('meta[name=tessera-token]').content;

  async function call(method, path, body) {
    const res = await fetch(path, {
      method,
      headers: { 'Content-Type': 'application/json', 'X-Tessera-Token': token },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    let data;
    try { data = await res.json(); }
    catch { throw new Error(`Server returned ${res.status} with no message.`); }
    if (!res.ok || data.ok === false) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  return {
    token,
    get:  (p)    => call('GET', p),
    post: (p, b) => call('POST', p, b || {}),
    del:  (p)    => call('DELETE', p, {}),
    mediaURL: (pid, item) => `/api/projects/${pid}/media/${item}?token=${encodeURIComponent(token)}`,
    thumbURL: (pid, item) => `/api/projects/${pid}/thumb/${item}?token=${encodeURIComponent(token)}`,
    downloadURL: (path) => `/api/download?path=${encodeURIComponent(path)}&token=${encodeURIComponent(token)}`,
  };
})();
