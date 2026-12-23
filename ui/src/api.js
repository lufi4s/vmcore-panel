let signedIn = false;
export const setSignedIn = v => { signedIn = v; };

export async function api(path, method = 'GET', body) {
  const r = await fetch('/api' + path, {method, headers: {'Content-Type': 'application/json', 'X-Requested-With': 'panel'},
    body: body ? JSON.stringify(body) : undefined});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { if (r.status === 401 && signedIn) location.reload(); throw new Error(j.error || r.statusText); }
  return j;
}

export const bytes = n => n == null ? '-' : n > 2 ** 30 ? (n / 2 ** 30).toFixed(1) + ' GB' : (n / 2 ** 20).toFixed(0) + ' MB';
export const cap = s => { const t = String(s ?? '').replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); };
export const planLabel = p => `${p.name} - ${p.cores} vCPU, ${p.ram} MB, ${p.disk} GB`;
export const uniqueOS = images => [...new Map(images.map(i => [i.key, i.label])).entries()]
  .sort((a, b) => a[1].localeCompare(b[1], undefined, {numeric: true}));
