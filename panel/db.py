"""SQLite schema and query helpers. Connections are autocommit; multi-statement decisions use tx()."""
import contextlib
import os
import sqlite3

import config

SCHEMA = """
create table if not exists users(id integer primary key, email text unique not null, name text,
  password_hash text not null, role text not null default 'customer', active integer default 1,
  vm_limit integer default 1, session_epoch integer default 0, created text default current_timestamp);
create table if not exists tokens(id integer primary key, user_id integer not null references users(id) on delete cascade,
  name text, hash text unique not null, created text default current_timestamp, last_used text);
create table if not exists nodes(id integer primary key, name text unique not null, url text not null,
  key text not null, fingerprint text not null, bridge text not null default 'br0', cpu_ratio real default 4.0,
  ram_ratio real default 1.0, ram_reserve_mb integer default 2048, disk_reserve_gb integer default 20,
  enabled integer default 1, verify_mode text default 'tcp');
create table if not exists plans(id integer primary key, name text unique not null, cores integer, ram integer,
  disk integer, net_mbps integer default 0, iops integer default 0, bandwidth_gb integer default 0,
  public integer default 1);
create table if not exists images(id integer primary key, node_id integer references nodes(id) on delete cascade,
  key text, distro text, version text, label text, type text default 'linux', verification text,
  enabled integer default 1, unique(node_id, key));
create table if not exists subnets(id integer primary key, name text, cidr text not null, gateway text,
  range_start text, range_end text, node_id integer references nodes(id) on delete set null,
  bridge text, vlan integer, dns text default '1.1.1.1', isolated integer default 0);
create table if not exists vms(id integer primary key, uuid text unique not null, user_id integer references users(id),
  node_id integer references nodes(id), name text, plan_id integer references plans(id),
  image_id integer references images(id), status text default 'creating', error text,
  subnet4_id integer, subnet6_id integer, ip4 text, ip6 text, mac text unique not null, ssh_key text,
  generation integer default 1, suspended integer default 0, firewall text, needs_reboot integer default 0,
  verified integer default 0, rx_total integer default 0, tx_total integer default 0, rx_last integer default 0,
  tx_last integer default 0, period text, throttled integer default 0, created text default current_timestamp);
create table if not exists ips(id integer primary key, subnet_id integer references subnets(id) on delete cascade,
  ip text unique not null, vm_id integer references vms(id) on delete set null, reserved integer default 0, note text);
create table if not exists jobs(id integer primary key, vm_id integer references vms(id) on delete cascade,
  kind text not null, state text default 'queued', step text, data text, attempts integer default 0,
  error text, heartbeat real default 0, created text default current_timestamp, updated text default current_timestamp);
create table if not exists settings(key text primary key, value text);
create table if not exists metrics(vm_id integer not null references vms(id) on delete cascade, ts integer not null,
  cpu real, mem integer, rx real, tx real, rd real, wr real, primary key(vm_id, ts)) without rowid;
create table if not exists audit(id integer primary key, ts text default current_timestamp, actor text, ip text,
  action text, target text, detail text);
"""

VM_SQL = """select v.*, u.email owner, n.name node_name, p.name plan_name, p.cores, p.ram, p.disk, p.bandwidth_gb,
  i.label image_label, i.type image_type, i.key image_key from vms v
  left join users u on u.id=v.user_id left join nodes n on n.id=v.node_id
  left join plans p on p.id=v.plan_id left join images i on i.id=v.image_id"""


def connect():
    c = sqlite3.connect(config.DB, timeout=30, check_same_thread=False, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("pragma foreign_keys=on")
    c.execute("pragma journal_mode=wal")
    return c


@contextlib.contextmanager
def tx(c):
    """Write transaction that takes the database lock up front, so check-then-allocate is atomic."""
    c.execute("begin immediate")
    try:
        yield c
    except BaseException:
        c.execute("rollback")
        raise
    c.execute("commit")


def qrows(conn, sql, *a):
    return [dict(r) for r in conn.execute(sql, a).fetchall()]


def qrow(conn, sql, *a):
    r = conn.execute(sql, a).fetchone()
    return dict(r) if r else None


def init_db():
    os.makedirs(config.DATA_DIR, exist_ok=True)
    c = connect()
    c.executescript(SCHEMA)
    # columns added after the first release: "create table if not exists" does not add them to an old database
    if "ip_priv" not in [r["name"] for r in c.execute("pragma table_info(vms)")]:
        c.execute("alter table vms add column ip_priv text")
    c.close()
    os.chmod(config.DB, 0o600)


def audit(conn, actor, action, target="", detail="", ip=None):
    conn.execute("insert into audit(actor,ip,action,target,detail) values(?,?,?,?,?)",
                 (actor, ip, action, str(target), (detail or "")[:500]))
