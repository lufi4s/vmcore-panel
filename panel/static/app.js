'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let me = null, timer = null;

async function api(path, method = 'GET', body) {
  const r = await fetch('/api' + path, {method, headers: {'Content-Type': 'application/json', 'X-Requested-With': 'panel'},
    body: body ? JSON.stringify(body) : undefined});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { if (r.status === 401 && me) location.reload(); throw new Error(j.error || r.statusText); }
  return j;
}
function toast(msg, err) {
  const d = document.createElement('div'); d.textContent = msg; if (err) d.className = 'e';
  $('#toast').append(d); setTimeout(() => d.remove(), err ? 7000 : 3500);
}
const run = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };
const bytes = n => n == null ? '-' : n > 2**30 ? (n/2**30).toFixed(1)+' GB' : (n/2**20).toFixed(0)+' MB';
const dur = s => s == null ? '-' : s > 86400 ? Math.floor(s/86400)+'d '+Math.floor(s%86400/3600)+'h' : Math.floor(s/3600)+'h '+Math.floor(s%3600/60)+'m';
const cap = s => { const t = String(s ?? '').replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); };
const pill = (s, label) => `<span class="pill ${esc(s)}">${esc(label ?? cap(s))}</span>`;

// ---- modal / forms --------------------------------------------------------
function closeModal() { $('#modal').style.display = 'none'; }
$('#modal').addEventListener('mousedown', e => { if (e.target.id === 'modal') closeModal(); });
function field(f) {
  const v = f.value ?? '', id = 'f-' + f.name;
  if (f.type === 'checkbox') return `<label class="check"><input type="checkbox" name="${f.name}" ${v ? 'checked' : ''}>${esc(f.label)}</label>`;
  let inp;
  if (f.type === 'select') inp = `<select id="${id}" name="${f.name}" ${f.req ? 'required' : ''}>${(f.options || []).map(o => `<option value="${esc(o[0])}" ${String(o[0]) === String(v) ? 'selected' : ''}>${esc(o[1])}</option>`).join('')}</select>`;
  else if (f.type === 'textarea') inp = `<textarea id="${id}" name="${f.name}" rows="3">${esc(v)}</textarea>`;
  else inp = `<input id="${id}" name="${f.name}" type="${f.type || 'text'}" value="${esc(v)}" placeholder="${esc(f.ph || '')}" ${f.req ? 'required' : ''} autocomplete="off">`;
  return `<label for="${id}">${esc(f.label)}</label>${inp}`;
}
function form(title, fields, submit, btn = 'Save', onchange) {
  $('#mbox').innerHTML = `<h2>${esc(title)}</h2><form class="body">${fields.map(field).join('')}
    <div class="foot"><button type="button" class="cancel">Cancel</button><button class="pri">${esc(btn)}</button></div></form>`;
  $('#modal').style.display = 'flex';
  const f = $('#mbox form'), go = f.querySelector('button.pri');
  f.querySelector('.cancel').onclick = closeModal;
  if (onchange) f.addEventListener('change', () => onchange(f));
  f.querySelector('input,select,textarea')?.focus();
  f.onsubmit = run(async e => {
    e.preventDefault();
    const d = {}; fields.forEach(x => { const el = f.elements[x.name]; d[x.name] = x.type === 'checkbox' ? el.checked : el.value; });
    go.disabled = true;                                   // a slow request must not be sent twice
    try { await submit(d); } finally { go.disabled = false; }
  });
}
function secretBox(title, lines, note = 'This is shown only once. Copy it now.') {
  $('#mbox').innerHTML = `<h2>${esc(title)}</h2><div class="body"><div class="card mono" style="user-select:all">${lines.map(l => esc(l)).join('<br>')}</div>
    ${note ? `<p class="mut">${esc(note)}</p>` : ''}<div class="foot"><button type="button" class="copy">Copy</button><button type="button" class="pri done">Done</button></div></div>`;
  $('#modal').style.display = 'flex';
  $('#mbox .done').onclick = closeModal;
  $('#mbox .copy').onclick = run(async () => { await navigator.clipboard.writeText(lines.join('\n')); toast('Copied'); });
}
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeModal(); });

// ---- layout / router --------------------------------------------------------
const ADMIN = [['', [['dashboard','Dashboard']]], ['Compute', [['vms','Virtual machines'],['images','OS templates'],['nodes','Nodes']]],
  ['Network', [['ippools','IP pools']]], ['Customers', [['users','Users'],['plans','Plans']]], ['System', [['email','Email'],['audit','Audit log'],['account','Account']]]];
const CUST = [['', [['vms','My servers'],['account','Account']]]];
const isAdmin = () => me.role === 'admin';
function layout() {
  const groups = isAdmin() ? ADMIN : CUST;
  const cur = (location.hash.slice(2) || groups[0][1][0][0]).split('/')[0];
  $('#nav').classList.remove('open');
  $('#nav').innerHTML = `<div class="top"><h1 class="brand"><i></i>VMCore</h1><button type="button" id="menu">Menu</button></div>` + groups.map(([name, pages]) => (name ? `<div class="group">${name}</div>` : '') +
      pages.map(p => `<a href="#/${p[0]}" class="${cur === p[0] ? 'on' : ''}">${p[1]}</a>`).join('')).join('') +
    `<div class="sp"></div><div class="who" title="${esc(me.email)}">${esc(me.email)}</div><a id="out">Sign out</a>`;
  document.title = (groups.flatMap(g => g[1]).find(p => p[0] === cur)?.[1] || 'VMCore') + ' - VMCore';
  $('#menu').onclick = () => $('#nav').classList.toggle('open');
  $('#out').onclick = async () => { await api('/logout', 'POST'); location.reload(); };
  if (isAdmin()) api('/update').then(u => {
    if ((u.available || u.updating) && !$('#upd')) $('#nav .sp').insertAdjacentHTML('afterend',
      `<a id="upd" href="#/dashboard">${u.updating ? 'Updating...' : 'Update available'}</a>`);
  }).catch(() => {});
}
function updateCard(u) {
  const v = c => c ? esc(c.slice(0, 7)) : 'unknown';
  const text = u.updating ? 'Updating now. The panel restarts during the update; this page reloads when it is done.'
    : u.available ? `New version ${v(u.latest.commit)}: ${esc(u.latest.message)}`
    : u.error ? esc(u.error) : u.current ? 'Up to date.' : 'Installed version is unknown (not installed from git).';
  return panel(`Panel version <span class="mono">${v(u.current)}</span>`,
    btn('check', 'Check for updates', '', 'sm', u.updating) + btn('update', 'Update now', '', 'sm pri', u.updating || !u.available),
    `<p class="mut">${text}</p>` + (u.failed && !u.updating ? '<p class="bad">The last update failed. See /root/vmcore/logs/update.log on the server.</p>' : ''));
}
async function route() {
  clearTimeout(timer); closeModal(); $('#main').onclick = null;
  layout();
  const [page, arg] = (location.hash.slice(2) || (isAdmin() ? 'dashboard' : 'vms')).split('/');
  const fn = P[page] || P.vms;
  try { await fn(arg); } catch (e) { $('#main').innerHTML = `<div class="card alert">${esc(e.message)}</div>`; }
}
window.addEventListener('hashchange', route);
const main = html => $('#main').innerHTML = html;
const poll = fn => { clearTimeout(timer); timer = setTimeout(run(fn), 4000); };
const clicks = fn => $('#main').onclick = run(async e => { const b = e.target.closest('[data-a]'); if (b) await fn(b.dataset.a, b.dataset.id, b); });
const btn = (a, label, id = '', cls = 'sm', off = false) => `<button class="${cls}" data-a="${a}" data-id="${esc(id)}" ${off ? 'disabled' : ''}>${esc(label)}</button>`;
const table = (heads, rowsHtml, empty) => `<div class="card flush"><div class="tw"><table><thead><tr>${heads.map(h => `<th>${h}</th>`).join('')}</tr></thead>
  <tbody>${rowsHtml || `<tr><td colspan="${heads.length}" class="empty">${empty}</td></tr>`}</tbody></table></div></div>`;
const panel = (heading, actions, body, flush) => `<section class="card flush"><header><h3>${heading}</h3><div class="row">${actions}</div></header>${flush ? `<div class="tw">${body}</div>` : `<div class="body">${body}</div>`}</section>`;
const title = (t, right = '', sub = '') => `<div class="head"><div><h2>${esc(t)}</h2>${sub ? `<p>${esc(sub)}</p>` : ''}</div><div class="row">${right}</div></div>`;
const rows = (list, fn, empty) => `<table><tbody>${list.map(fn).join('') || `<tr><td class="empty">${empty}</td></tr>`}</tbody></table>`;
const planLabel = p => `${p.name} - ${p.cores} vCPU, ${p.ram} MB, ${p.disk} GB`;
const uniqueOS = images => [...new Map(images.map(i => [i.key, i.label])).entries()].sort((a, b) => a[1].localeCompare(b[1], undefined, {numeric: true}));

const P = {};

P.dashboard = async () => {
  const [d, u] = await Promise.all([api('/dashboard'), api('/update')]);
  const stat = (n, label, warn) => `<div><b class="${warn && n ? 'bad' : ''}">${n}</b><span>${label}</span></div>`;
  main(title('Dashboard') + `<div class="stats">${stat(d.vms, 'Virtual machines')}${stat(d.customers, 'Customers')}${stat(d.ips_used, 'IPs in use')}${stat(d.subnets, 'Subnets')}${stat(d.errors, 'Servers in error', 1)}${stat(d.stalled_jobs, 'Jobs needing attention', 1)}</div>` +
    table(['Node', 'Status', 'CPUs', 'Memory', 'Disk free', 'KVM'], d.nodes.map(n => `<tr><td>${esc(n.name)}</td><td>${n.online ? pill('online') : pill('offline')}${n.error ? `<div class="sub">${esc(n.error)}</div>` : ''}</td>
      <td>${n.online ? n.cpus : '-'}</td><td>${n.online ? bytes(n.mem_total) : '-'}</td><td>${n.online ? bytes(n.disk_free) + ' of ' + bytes(n.disk_total) : '-'}</td><td>${n.online ? (n.kvm ? 'Yes' : '<span class="bad">No</span>') : '-'}</td></tr>`).join(''), 'No nodes yet. Add one on the Nodes page.') + updateCard(u));
  const waitForUpdate = () => { clearTimeout(timer); timer = setTimeout(async () => {
    try { if (!(await api('/update')).updating) return location.reload(); } catch (e) { /* panel is restarting */ }
    waitForUpdate();
  }, 5000); };
  if (u.updating) waitForUpdate();
  clicks(async a => {
    if (a === 'check') { await api('/update?check=1'); route(); }
    if (a === 'update' && confirm('Update VMCore now? The panel and node agent restart. Running VMs stay up.')) {
      await api('/update', 'POST'); route();
    }
  });
};

const osName = k => { const [d, v] = k.split('-');
  return `${{ubuntu: 'Ubuntu', debian: 'Debian', almalinux: 'AlmaLinux', rocky: 'Rocky Linux'}[d] || d} ${v}`; };
function syncView(s) {
  const c = s.current, pct = c && c.size ? Math.floor(c.bytes * 100 / c.size) : null;
  const failed = Object.entries(s.results || {}).filter(([, r]) => r !== 'ok');
  let html = '';
  if (s.running && c) html = `<p>Image ${s.done + 1} of ${s.total}: <b>${esc(c.key)}</b> - ${c.stage === 'download'
    ? `downloading ${bytes(c.bytes)}${c.size ? ' of ' + bytes(c.size) + ' (' + pct + '%)' : ''}` : c.stage === 'verify' ? 'verifying checksum' : 'checking signature'}</p>
    <div class="bar"><i style="width:${c.stage === 'download' ? pct || 0 : 100}%"></i></div>`;
  else if (s.running) html = '<p>Starting...</p>';
  else html = `<p>Finished: ${Object.keys(s.results || {}).length - failed.length} of ${s.total || 0} images ready.</p>`;
  if (s.running && s.total) html += `<p class="mut">Total: ${s.done} of ${s.total} images done</p><div class="bar"><i style="width:${Math.floor(s.done * 100 / s.total)}%"></i></div>`;
  if (!(s.keys || []).length) return html + failed.map(([k, r]) => `<p style="color:var(--err)">${esc(k)}: ${esc(r)}</p>`).join('');
  return html + `<table><tr><th>OS image (${s.total} total)</th><th>Status</th></tr>${s.keys.map(k => {
    const r = (s.results || {})[k];
    const status = r === 'ok' ? 'Ready' : r ? `<span style="color:var(--err)">Failed: ${esc(r)}</span>`
      : s.running && c && c.key === k ? (c.stage === 'download' ? 'Downloading' + (pct === null ? '' : ' ' + pct + '%') : 'Checking')
      : s.running ? '<span class="mut">Waiting</span>' : '<span class="mut">Not done</span>';
    return `<tr><td>${esc(osName(k))}</td><td>${status}</td></tr>`;
  }).join('')}</table>`;
}
// keeps the progress cards of busy nodes fresh; a node that was never busy gets no card
async function watchSync(ns, started) {
  clearTimeout(timer);
  let busy = false;
  for (const n of ns) {
    let s;
    try { s = await api(`/nodes/${n.id}/image-status`); } catch (e) { busy = busy || !!$(`#sync-${n.id} .card`); continue; }
    const el = $(`#sync-${n.id}`);
    if (!el) return;                       // the user left the page
    if (s.running || el.firstChild || n.id == started)
      el.innerHTML = panel(`OS images on ${esc(n.name)}`, '', syncView(s));
    busy = busy || s.running;
  }
  clearTimeout(timer);
  if (busy) timer = setTimeout(() => watchSync(ns), 2000);
}

P.nodes = async () => {
  const ns = await api('/nodes');
  main(title('Nodes', btn('add', 'Add node', '', 'pri')) + ns.map(n => `<div id="sync-${n.id}"></div>`).join('') + table(['Name', 'Agent', 'Bridge', 'Status', ''],
    ns.map(n => `<tr><td>${esc(n.name)}</td><td class="mono">${esc(n.url)}</td><td>${esc(n.bridge)}</td><td>${n.enabled ? pill('enabled') : pill('disabled')}</td>
    <td><div class="row end">${btn('health', 'Health', n.id)}${btn('sync', 'Fetch OS images', n.id)}${btn('tog', n.enabled ? 'Disable' : 'Enable', n.id)}${btn('del', 'Delete', n.id, 'sm danger')}</div></td></tr>`).join(''), 'No nodes yet.') +
    `<p class="mut">On a new node run <span class="mono">install.sh --node-only</span>; it prints the URL, key and certificate fingerprint to enter here.</p>`);
  watchSync(ns);
  clicks(async (a, id) => {
    if (a === 'add') form('Add node', [{name:'name',label:'Name',req:1},{name:'url',label:'Agent URL',req:1,ph:'https://192.0.2.10:8765'},
      {name:'key',label:'Agent key',type:'password',req:1},{name:'fingerprint',label:'Certificate SHA-256 fingerprint',req:1},
      {name:'bridge',label:'Default bridge',value:'br0',req:1},{name:'ram_ratio',label:'RAM overcommit ratio',value:'1.0'},{name:'cpu_ratio',label:'vCPU overcommit ratio',value:'4'},
      {name:'disk_reserve_gb',label:'Disk reserve (GB)',value:'20'},{name:'verify_mode',label:'Guest verification',type:'select',options:[['tcp','Require SSH/RDP to answer'],['none','Skip (shown as unverified)']]}],
      async d => { await api('/nodes', 'POST', d); closeModal(); P.nodes(); }, 'Add');
    if (a === 'health') { const h = await api(`/nodes/${id}/health`); secretBox('Node health', [`KVM: ${h.kvm ? 'available' : 'NOT AVAILABLE'}`, `libvirt: ${h.libvirt ? 'ok' : 'FAILED'}`, `CPUs: ${h.cpus}`, `Memory: ${bytes(h.mem_total)}`, `Disk free: ${bytes(h.disk_free)}`, `Bridges: ${h.bridges.join(', ')}`, `VLAN support: ${h.vlan ? 'yes' : 'no parent interface configured'}`], ''); }
    if (a === 'sync') { const r = await api(`/nodes/${id}/sync-images`, 'POST'); toast(r.running ? 'Image download started on the node; it can take several minutes.' : 'Image list refreshed'); await watchSync(ns, id); }
    if (a === 'tog') { await api(`/nodes/${id}`, 'PUT', {enabled: !ns.find(n => n.id == id).enabled}); P.nodes(); }
    if (a === 'del' && confirm('Delete node?')) { await api(`/nodes/${id}`, 'DELETE'); P.nodes(); }
  });
};

P.images = async () => {
  const im = await api('/images');
  main(title('OS templates') + table(['Operating system', 'Key', 'Node', 'Verified by', 'Status', ''],
    im.map(i => `<tr><td>${esc(i.label)}</td><td class="mono">${esc(i.key)}</td><td>${esc(i.node_name)}</td><td>${esc(i.verification)}</td><td>${i.enabled ? pill('enabled') : pill('disabled')}</td>
    <td><div class="row end">${btn('ren', 'Rename', i.id)}${btn('tog', i.enabled ? 'Disable' : 'Enable', i.id)}</div></td></tr>`).join(''), 'No images yet. Use "Fetch OS images" on the Nodes page.') +
    `<p class="mut">Windows templates are imported on the node with <span class="mono">vmagent.py images import-windows</span> (see docs/WINDOWS.md).</p>`);
  clicks(async (a, id) => {
    const i = im.find(x => x.id == id);
    if (a === 'ren') form('Rename image', [{name:'label',label:'Label',value:i.label,req:1}], async d => { await api(`/images/${id}`, 'PUT', d); closeModal(); P.images(); });
    if (a === 'tog') { await api(`/images/${id}`, 'PUT', {enabled: !i.enabled}); P.images(); }
  });
};

P.plans = async () => {
  const ps = await api('/plans');
  const fields = p => [{name:'name',label:'Name',req:1,value:p?.name},{name:'cores',label:'vCPU cores',req:1,value:p?.cores ?? 1,type:'number'},
    {name:'ram',label:'RAM (MB)',req:1,value:p?.ram ?? 2048,type:'number'},{name:'disk',label:'Disk (GB)',req:1,value:p?.disk ?? 40,type:'number'},
    {name:'net_mbps',label:'Port speed limit, Mbps (0 = unlimited)',value:p?.net_mbps ?? 0,type:'number'},{name:'bandwidth_gb',label:'Monthly traffic, GB (0 = unlimited; over limit = 1 Mbps)',value:p?.bandwidth_gb ?? 0,type:'number'},
    {name:'iops',label:'Disk IOPS limit (0 = unlimited)',value:p?.iops ?? 0,type:'number'},{name:'public',label:'Customers can order this plan',type:'checkbox',value:p ? p.public : 1}];
  main(title('Plans', btn('add', 'Create plan', '', 'pri')) + table(['Name', 'vCPU', 'RAM', 'Disk', 'Speed', 'Traffic', 'Public', ''],
    ps.map(p => `<tr><td>${esc(p.name)}</td><td>${p.cores}</td><td>${p.ram} MB</td><td>${p.disk} GB</td><td>${p.net_mbps ? p.net_mbps + ' Mbps' : 'Unlimited'}</td><td>${p.bandwidth_gb ? p.bandwidth_gb + ' GB' : 'Unlimited'}</td><td>${p.public ? 'Yes' : 'No'}</td>
    <td><div class="row end">${btn('edit', 'Edit', p.id)}${btn('del', 'Delete', p.id, 'sm danger')}</div></td></tr>`).join(''), 'No plans yet.'));
  clicks(async (a, id) => {
    if (a === 'add') form('Create plan', fields(), async d => { await api('/plans', 'POST', d); closeModal(); P.plans(); }, 'Create');
    if (a === 'edit') form('Edit plan', fields(ps.find(p => p.id == id)), async d => { await api(`/plans/${id}`, 'PUT', d); closeModal(); P.plans(); });
    if (a === 'del' && confirm('Delete plan?')) { await api(`/plans/${id}`, 'DELETE'); P.plans(); }
  });
};

P.ippools = async arg => {
  if (arg) return ipDetail(arg);
  const [ss, ns] = await Promise.all([api('/subnets'), api('/nodes')]);
  main(title('IP pools', btn('add', 'Add subnet', '', 'pri')) + table(['Name', 'CIDR', 'Gateway', 'Range', 'Node', 'Bridge / VLAN', 'Used', ''],
    ss.map(s => `<tr><td><a href="#/ippools/${s.id}">${esc(s.name)}</a>${s.problem ? `<div class="bad">Not used: ${esc(s.problem)}</div>` : ''}</td><td class="mono">${esc(s.cidr)}</td><td class="mono">${esc(s.gateway || '-')}</td>
    <td class="mono">${esc(s.range_start || 'auto')} - ${esc(s.range_end || 'auto')}</td><td>${esc(s.node_name || 'any')}</td><td>${esc(s.bridge || 'node default')}${s.vlan ? ' / VLAN ' + s.vlan : ''}</td><td>${s.used} / ${s.total}</td>
    <td><div class="row end">${btn('del', 'Delete', s.id, 'sm danger')}</div></td></tr>`).join(''), 'No subnets yet.'));
  clicks(async (a, id) => {
    if (a === 'add') form('Add subnet / IP pool', [
      {name:'name',label:'Name',req:1,ph:'Public IPv4'},{name:'cidr',label:'Subnet (CIDR)',req:1,ph:'203.0.113.0/24'},{name:'gateway',label:'Gateway',ph:'203.0.113.1'},
      {name:'range_start',label:'Pool start (required for public and IPv6 pools)'},{name:'range_end',label:'Pool end (required for public and IPv6 pools)'},
      {name:'node_id',label:'Restrict to node',type:'select',options:[['','Any node'],...ns.map(n => [n.id, n.name])]},
      {name:'bridge',label:'Bridge override (optional)'},{name:'vlan',label:'VLAN tag (optional)',type:'number'},{name:'dns',label:'DNS servers (comma separated)',value:'1.1.1.1'},
      {name:'isolated',label:'Block direct VM-to-VM traffic on the bridge',type:'checkbox'}],
      async d => { await api('/subnets', 'POST', d); closeModal(); P.ippools(); }, 'Add');
    if (a === 'del' && confirm('Delete subnet?')) { await api(`/subnets/${id}`, 'DELETE'); P.ippools(); }
  });
};
async function ipDetail(sid, page = 0) {
  const [r, ss] = await Promise.all([api(`/subnets/${sid}/ips?page=${page}`), api('/subnets')]);
  const s = ss.find(x => x.id == sid);
  main(title(`${s.name} ${s.cidr}`, `<a href="#/ippools" class="btn">Back</a>${btn('res', 'Reserve IP', '', 'pri')}`) +
    `<div class="card"><div class="ipgrid">${r.ips.map(i => `<div class="${i.status}"><b class="mono">${esc(i.ip)}</b><br><span class="mut">${i.status === 'used' ? esc(i.vm_name || 'VM') : i.status === 'reserved' ? 'reserved ' + esc(i.note || '') : i.status}</span>
    ${i.status === 'reserved' ? ` <a data-a="unres" data-id="${i.ip_id}">release</a>` : ''}</div>`).join('')}</div>
    <p class="row">Page ${page + 1} / ${r.pages} ${btn('prev', 'Prev', '', 'sm', !page)}${btn('next', 'Next', '', 'sm', page + 1 >= r.pages)}</p></div>`);
  clicks(async (a, id) => {
    if (a === 'prev') await ipDetail(sid, page - 1);
    if (a === 'next') await ipDetail(sid, page + 1);
    if (a === 'unres') { await api(`/ips/${id}`, 'DELETE'); await ipDetail(sid, page); }
    if (a === 'res') form('Reserve IP', [{name:'ip',label:'IP address',req:1},{name:'note',label:'Note'}], async d => { await api(`/subnets/${sid}/reserve`, 'POST', d); closeModal(); ipDetail(sid, page); }, 'Reserve');
  });
}

P.users = async () => {
  const us = await api('/users');
  main(title('Users', btn('add', 'Add user', '', 'pri')) + table(['Name', 'Email', 'Role', 'Servers / limit', 'Status', ''],
    us.map(u => `<tr><td>${esc(u.name)}</td><td>${esc(u.email)}</td><td>${cap(u.role)}</td><td>${u.vms} / ${u.role === 'admin' ? '-' : u.vm_limit}</td><td>${u.active ? pill('enabled', 'Active') : pill('disabled')}</td>
    <td><div class="row end">${btn('lim', 'Limit', u.id)}${btn('pw', 'Reset password', u.id)}${btn('act', u.active ? 'Disable' : 'Enable', u.id)}${btn('del', 'Delete', u.id, 'sm danger')}</div></td></tr>`).join(''), 'No users.'));
  clicks(async (a, id) => {
    const u = us.find(x => x.id == id);
    if (a === 'add') form('Add user', [{name:'name',label:'Name'},{name:'email',label:'Email',type:'email',req:1},{name:'role',label:'Role',type:'select',options:[['customer','Customer'],['admin','Administrator']]},
      {name:'vm_limit',label:'Server limit (customers)',type:'number',value:1},{name:'password',label:'Password (blank = generate)'}],
      async d => { const r = await api('/users', 'POST', d); secretBox('User created', ['Email: ' + d.email, 'Password: ' + r.password]); P.users(); }, 'Create');
    if (a === 'lim') form('Server limit', [{name:'vm_limit',label:'Maximum servers',type:'number',value:u.vm_limit}], async d => { await api(`/users/${id}`, 'PUT', d); closeModal(); P.users(); });
    if (a === 'pw' && confirm('Reset password?')) { const r = await api(`/users/${id}`, 'PUT', {reset_password: true}); secretBox('New password', ['Password: ' + r.password]); }
    if (a === 'act') { await api(`/users/${id}`, 'PUT', {active: !u.active}); P.users(); }
    if (a === 'del' && confirm('Delete user?')) { await api(`/users/${id}`, 'DELETE'); P.users(); }
  });
};

P.email = async () => {
  const c = await api('/settings/email');
  main(title('Email', (c.configured ? btn('test', 'Send test email', '', '') : '') + btn('edit', 'SMTP settings', '', 'pri')) +
    `<div class="card"><p>${c.configured ? `Sending through <b>${esc(c.host)}:${c.port}</b> as <b>${esc(c.user)}</b>.` : 'Email is not set up yet.'}</p>
    <p class="mut">Customers get an email when a new server is ready. Passwords are never emailed. For Gmail use an app password, not the account password.</p></div>`);
  clicks(async a => {
    if (a === 'edit') form('SMTP settings', [{name:'host',label:'SMTP server',value:c.host || 'smtp.gmail.com',req:1},{name:'port',label:'Port (587 or 465)',type:'number',value:c.port || 587},
      {name:'user',label:'Email address',type:'email',value:c.user,req:1},{name:'password',label:c.configured ? 'Password (blank = keep)' : 'App password',type:'password'}],
      async d => { await api('/settings/email', 'PUT', d); closeModal(); P.email(); });
    if (a === 'test') form('Send test email', [{name:'to',label:'Send to',type:'email',value:c.user,req:1}],
      async d => { await api('/settings/email/test', 'POST', d); closeModal(); toast('Test email sent'); }, 'Send');
  });
};

P.audit = async () => {
  const a = await api('/audit');
  main(title('Audit log') + table(['Time (UTC)', 'Actor', 'From', 'Action', 'Target', 'Detail'],
    a.map(r => `<tr><td>${esc(r.ts)}</td><td>${esc(r.actor)}</td><td>${esc(r.ip || '')}</td><td>${esc(r.action)}</td><td>${esc(r.target)}</td><td>${esc(r.detail)}</td></tr>`).join(''), 'Empty.'));
};

const BUSY = ['creating', 'reinstalling', 'booting', 'busy', 'deleting'];
P.vms = async arg => {
  if (arg) return vmDetail(arg);
  const vs = await api('/vms');
  main(title(isAdmin() ? 'Virtual machines' : 'My servers', btn('add', isAdmin() ? 'Create VM' : 'New server', '', 'pri')) +
    table(['Name', ...(isAdmin() ? ['Owner', 'Node'] : []), 'Plan', 'OS', 'IP address', 'Status', ''],
      vs.map(v => `<tr><td><a href="#/vms/${v.id}"><b>${esc(v.name)}</b></a></td>${isAdmin() ? `<td>${esc(v.owner)}</td><td>${esc(v.node_name)}</td>` : ''}<td>${esc(v.plan_name)}</td><td>${esc(v.image_label)}</td>
      <td class="mono">${esc([v.ip4, v.ip6].filter(Boolean).join(', '))}${v.ip_priv ? `<div class="sub">private ${esc(v.ip_priv)}</div>` : ''}</td><td>${v.suspended ? pill('suspended') : pill(v.status)}</td><td><div class="row end"><a href="#/vms/${v.id}" class="btn sm">Manage</a></div></td></tr>`).join(''), isAdmin() ? 'No virtual machines yet.' : 'You have no servers yet. Use "New server" to create one.'));
  if (vs.some(v => BUSY.includes(v.status))) poll(() => P.vms());
  clicks(async a => { if (a === 'add') await createVM(); });
};

async function createVM() {
  const [plans, images, users] = await Promise.all([api('/plans'), api('/images'), isAdmin() ? api('/users') : []]);
  const os = uniqueOS(images.filter(i => i.enabled !== 0));
  if (!plans.length || !os.length) return toast('No plans or operating systems are available yet.', true);
  form(isAdmin() ? 'Create VM' : 'New server', [
    ...(isAdmin() ? [{name:'user_id',label:'Owner',type:'select',options:users.map(u => [u.id, u.email])}] : []),
    {name:'image',label:'Operating system and version',type:'select',options:os},
    {name:'plan_id',label:'Plan',type:'select',options:plans.map(p => [p.id, planLabel(p)])},
    {name:'name',label:'Hostname',req:1,ph:'web01'},
    {name:'password',label:'Root / Administrator password (10+ characters, blank = generate)'},
    {name:'ssh_key',label:'SSH public key (optional)',type:'textarea'}],
    async d => { const r = await api('/vms', 'POST', d); secretBox('Your server is being created', ['Hostname: ' + d.name, 'Login: root (Windows: Administrator)', 'Password: ' + r.password]); P.vms(); }, 'Create');
}

async function vmDetail(id) {
  const v = await api(`/vms/${id}`);
  const up = ['active', 'unreachable'].includes(v.status) && (!v.suspended || isAdmin());
  let live = {}, snaps = [], backups = [], fw = {default_in: 'accept', rules: []};
  if (up) [live, snaps, backups, fw] = await Promise.all([api(`/vms/${id}/live`).catch(() => ({})), api(`/vms/${id}/snapshots`).catch(() => []), api(`/vms/${id}/backups`).catch(() => []), api(`/vms/${id}/firewall`)]);
  const meter = (label, frac, text) => `<div><div class="row"><b>${label}</b><span>${esc(text)}</span></div><div class="bar"><i style="width:${Math.min(100, (frac || 0) * 100).toFixed(0)}%"></i></div></div>`;
  const used = (v.rx_total || 0) + (v.tx_total || 0);
  const state = v.suspended ? pill('suspended') : v.status === 'active' && live.state === 'shut off' ? pill('stopped') : pill(v.status);
  const fact = (label, value) => `<div><dt>${label}</dt><dd>${value}</dd></div>`;
  const force = ['deleting', 'error', 'unreachable', 'missing'].includes(v.status) ? btn('force', 'Force delete (node lost)', '', 'danger') : '';
  main(`<div class="head"><div><h2>${esc(v.name)}</h2>${state}</div><a href="#/vms" class="btn">Back to list</a></div>
    ${v.error ? `<div class="card alert">${esc(v.error)}</div>` : ''}
    ${panel('Power and access', '', `<div class="row">
      ${['start', 'shutdown', 'reboot', 'stop'].map(a => btn(a, {start: 'Start', shutdown: 'Shut down', reboot: 'Reboot', stop: 'Force off'}[a], '', '', !up || v.suspended)).join('')}
      ${btn('con', 'Open console', '', 'pri', !up)}${btn('pw', 'Reset password', '', '', !up)}${btn('re', 'Rebuild', '', '', !(up || v.status === 'error'))}</div>
      ${v.needs_reboot ? '<p class="mut" style="margin-top:12px">New CPU and RAM values apply after a full stop and start.</p>' : ''}`)}
    ${panel('Details', '', `<dl class="facts" style="margin:0">
      ${fact('IP address', `<span class="mono">${esc([v.ip4, v.ip6].filter(Boolean).join(' / ') || '-')}</span>${v.ip_priv ? `<div class="sub mono">private ${esc(v.ip_priv)}</div>` : ''}`)}
      ${fact('Plan', `${esc(v.plan_name)}<div class="sub">${v.cores} vCPU, ${v.ram} MB RAM, ${v.disk} GB disk</div>`)}
      ${fact('Operating system', esc(v.image_label))}
      ${isAdmin() ? fact('Owner', `${esc(v.owner)}<div class="sub">on ${esc(v.node_name)}</div>`) : ''}</dl>`)}
    ${panel('Usage', '', `<div class="meters">
      ${meter('CPU', live.cpu, live.cpu != null ? (live.cpu * 100).toFixed(0) + '%' : '-')}
      ${meter('RAM', live.mem / live.maxmem, live.mem != null ? `${bytes(live.mem)} / ${bytes(live.maxmem)}` : '-')}
      ${meter('Disk on host', live.disk_used / live.disk_total, live.disk_used != null ? `${bytes(live.disk_used)} / ${bytes(live.disk_total)}` : '-')}
      ${meter('Traffic this month', v.bandwidth_gb ? used / (v.bandwidth_gb * 1e9) : 0, `${bytes(used)}${v.bandwidth_gb ? ' / ' + v.bandwidth_gb + ' GB' : ''}${v.throttled ? ' (limited)' : ''}`)}</div>`)}
    ${up ? panel('Inbound firewall', btn('fwdef', fw.default_in === 'accept' ? 'Block everything else' : 'Allow everything else') + btn('fwadd', 'Add rule'),
        `<table><thead><tr><th>Action</th><th>Protocol</th><th>Ports</th><th>Source</th><th></th></tr></thead><tbody>
        ${fw.rules.map((r, i) => `<tr><td>${r.action === 'accept' ? 'Allow' : 'Block'}</td><td>${esc(r.proto.toUpperCase())}</td><td>${esc(r.ports || 'All')}</td><td>${esc(r.source || 'Any')}</td><td><div class="row end">${btn('fwdel', 'Remove', i)}</div></td></tr>`).join('')}
        <tr><td colspan="5" class="mut">Everything else is ${fw.default_in === 'accept' ? 'allowed' : 'blocked'}.</td></tr></tbody></table>`, true) +
      `<div class="two">${panel('Snapshots', btn('snap', 'Take snapshot'), rows(snaps, s => `<tr><td class="mono">${esc(s)}</td><td><div class="row end">${btn('srev', 'Revert', s)}${btn('sdel', 'Delete', s, 'sm danger')}</div></td></tr>`, 'No snapshots.'), true)}
      ${panel('Backups', btn('bak', 'Back up now'), rows(backups, b => `<tr><td class="mono">${esc(b.name)}</td><td>${bytes(b.size)}</td><td><div class="row end">${btn('brest', 'Restore', b.name)}${btn('bdel', 'Delete', b.name, 'sm danger')}</div></td></tr>`, 'No backups.'), true)}</div>` : ''}
    ${isAdmin() ? panel('Administration', '', `<div class="row">${btn('sus', v.suspended ? 'Unsuspend' : 'Suspend', '', '')}${btn('rs', 'Change plan', '', '', !up)}${btn('vf', 'Re-verify', '', '', !up)}${btn('del', 'Delete server', '', 'danger')}${force}</div>
      ${v.job ? `<p class="mut" style="margin-top:12px">Last job: ${esc(v.job.kind)}, step ${esc(v.job.step)}, ${esc(v.job.state)} ${esc(v.job.error || '')} ${['stalled','failed_verify'].includes(v.job.state) ? btn('jretry', 'Retry', v.job.id) + (v.job.kind === 'create' ? btn('jroll', 'Roll back', v.job.id) : '') : ''}</p>` : ''}`) : ''}`);
  const again = () => vmDetail(id), call = async (path, method, body, msg) => { await api(`/vms/${id}${path}`, method, body); if (msg) toast(msg); await again(); };
  if (BUSY.includes(v.status)) poll(again);
  clicks(async (a, arg) => {
    if (['start', 'shutdown', 'reboot', 'stop'].includes(a)) { if (a === 'stop' && !confirm('Force power off?')) return; await call('/action', 'POST', {action: a}, a + ' sent'); }
    if (a === 'con') { const r = await api(`/vms/${id}/console`, 'POST'); sessionStorage.setItem('con', JSON.stringify(r)); window.open(`/console/${id}`, '_blank'); }
    if (a === 'pw') form('Reset password', [{name:'password',label:'New password (blank = generate)'}], async d => { const r = await api(`/vms/${id}/password`, 'POST', d); secretBox('New password', ['Password: ' + r.password, r.reboot ? 'The server is restarting to apply it.' : 'Applied.']); again(); }, 'Reset');
    if (a === 're') { const os = uniqueOS((await api('/images')).filter(i => !isAdmin() || i.node_id == v.node_id));
      form('Rebuild (ALL DATA ON THE DISK IS ERASED)', [{name:'image',label:'Operating system',type:'select',options:os,value:v.image_key},{name:'password',label:'New password (blank = generate)'},{name:'ssh_key',label:'SSH public key (optional)',type:'textarea'}],
        async d => { const r = await api(`/vms/${id}/rebuild`, 'POST', d); secretBox('Rebuilding', ['Password: ' + r.password]); again(); }, 'Erase and rebuild'); }
    if (a === 'sus') await call('/suspend', 'POST', {suspend: !v.suspended});
    if (a === 'rs') { const ps = await api('/plans'); form('Change plan (disk can only grow)', [{name:'plan_id',label:'New plan',type:'select',options:ps.map(p => [p.id, planLabel(p)])},{name:'reboot',label:'Power cycle now to apply CPU/RAM',type:'checkbox'}],
      async d => { await api(`/vms/${id}/resize`, 'POST', d); closeModal(); again(); }, 'Apply'); }
    if (a === 'vf') await call('/verify', 'POST');
    if (a === 'force' && confirm('Only for a node that is gone. The record is removed; the disk on the node is NOT deleted and its IP stays reserved. Continue?')) { await api(`/vms/${id}?force=1`, 'DELETE'); location.hash = '#/vms'; }
    if (a === 'del' && confirm('Delete this server, its disk and its backups permanently?')) { await api(`/vms/${id}`, 'DELETE'); location.hash = '#/vms'; }
    if (a === 'jretry' || a === 'jroll') { await api(`/jobs/${arg}/${a === 'jretry' ? 'retry' : 'rollback'}`, 'POST'); await again(); }
    if (a === 'fwdef') { const next = fw.default_in === 'accept' ? 'drop' : 'accept'; if (next === 'drop' && !confirm('Only traffic allowed by your rules will reach the server (including SSH). Continue?')) return; await call('/firewall', 'PUT', {default_in: next, rules: fw.rules}); }
    if (a === 'fwdel') await call('/firewall', 'PUT', {default_in: fw.default_in, rules: fw.rules.filter((_, i) => i != arg)});
    if (a === 'fwadd') form('Add firewall rule', [{name:'action',label:'Action',type:'select',options:[['accept','Allow'],['drop','Block']]},{name:'proto',label:'Protocol',type:'select',options:[['tcp','TCP'],['udp','UDP'],['icmp','ICMP'],['any','Any']]},
      {name:'ports',label:'Port or range (TCP/UDP)',ph:'22 or 8000-8100'},{name:'source',label:'Source CIDR (blank = any)',ph:'203.0.113.0/24'}],
      async d => { await api(`/vms/${id}/firewall`, 'PUT', {default_in: fw.default_in, rules: [...fw.rules, d]}); closeModal(); again(); }, 'Add');
    if (a === 'snap') await call('/snapshots', 'POST', {}, 'Snapshot started');
    if (a === 'srev' && confirm('Revert the disk to this snapshot? Newer data is lost.')) await call(`/snapshots/${arg}/revert`, 'POST');
    if (a === 'sdel' && confirm('Delete snapshot?')) await call(`/snapshots/${arg}`, 'DELETE');
    if (a === 'bak') await call('/backups', 'POST', {}, 'Backup started');
    if (a === 'brest' && confirm('Restore this backup? The current disk and its snapshots are replaced.')) await call(`/backups/${arg}/restore`, 'POST');
    if (a === 'bdel' && confirm('Delete backup?')) await call(`/backups/${arg}`, 'DELETE');
  });
}

P.account = async () => {
  const tokens = await api('/tokens');
  main(title('Account') + panel('Profile', btn('pw', 'Change password'), `<p><b>${esc(me.name)}</b><br><span class="mut">${esc(me.email)}</span></p>`) +
    panel('API tokens', btn('tok', 'Create token'), rows(tokens, t => `<tr><td>${esc(t.name)}</td><td class="mut">Created ${esc(t.created)}, last used ${esc(t.last_used || 'never')}</td><td><div class="row end">${btn('rev', 'Revoke', t.id, 'sm danger')}</div></td></tr>`, 'No API tokens.'), true) +
    `<p class="mut">Send a token as <span class="mono">Authorization: Bearer &lt;token&gt;</span>. See docs/API.md.</p>`);
  clicks(async (a, id) => {
    if (a === 'pw') form('Change password', [{name:'current',label:'Current password',type:'password',req:1},{name:'new',label:'New password (min 10)',type:'password',req:1}], async d => { await api('/me/password', 'POST', d); closeModal(); toast('Password changed'); });
    if (a === 'tok') form('Create API token', [{name:'name',label:'Name',value:'api'}], async d => { const r = await api('/tokens', 'POST', d); P.account().then(() => secretBox('API token', [r.token])); }, 'Create');
    if (a === 'rev' && confirm('Revoke token?')) { await api(`/tokens/${id}`, 'DELETE'); P.account(); }
  });
};

// ---- boot ---------------------------------------------------------------------
$('#lf').onsubmit = run(async e => {
  e.preventDefault(); const f = e.target;
  me = await api('/login', 'POST', {email: f.email.value, password: f.password.value}); start();
});
function start() { $('#login').style.display = 'none'; $('#app').style.display = 'block'; route(); }
api('/me').then(u => { me = u; start(); }).catch(() => {});
