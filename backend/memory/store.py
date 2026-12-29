"""双向个性化记忆（组员 A 的模块）——SQLite 实现。

- 本人档案（subject = "self"）：自己的常用语、表达偏好。
- 联系人档案（subject = 联系人编号）：只有对方授权后才能读写；撤回授权立即清除。
- 授权检查全部在服务端完成，前端传来的联系人编号本身不代表有权读取。
"""
import os
from contextlib import closing, contextmanager
import sqlite3
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("MC_DB_PATH", os.path.join(ROOT, "data", "memory.db"))
SELF = "self"
OWNER = "demo-user"  # 样例只有一个登录用户


@contextmanager
def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    # 内层事务负责提交/回滚，外层确保异常路径也关闭连接，释放 Windows 文件句柄。
    with closing(sqlite3.connect(DB_PATH)) as c:
        c.row_factory = sqlite3.Row
        with c:
            yield c


def init_db(reset=False):
    with _conn() as c:
        if reset:
            c.execute("DROP TABLE IF EXISTS contacts")
            c.execute("DROP TABLE IF EXISTS preferences")
        c.execute("""CREATE TABLE IF NOT EXISTS contacts(
            contact_id TEXT PRIMARY KEY, owner TEXT, name TEXT, note TEXT, authorized INTEGER)""")
        c.execute("""CREATE TABLE IF NOT EXISTS preferences(
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, subject TEXT,
            phrase TEXT, meaning TEXT, scene TEXT, source TEXT, created_at REAL)""")
        if c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0:
            c.execute("INSERT INTO contacts VALUES('demo-alex', ?, 'Alex', '小组讨论的组员（模拟联系人）', 1)", (OWNER,))
            c.execute("INSERT INTO contacts VALUES('demo-bella', ?, 'Bella', '导师（模拟联系人，未授权）', 0)", (OWNER,))
            now = time.time()
            seeds = [
                (SELF, "表达风格", "偏好直接的短句", "全部场景", "本人设置"),
                (SELF, "显示偏好", "默认只看简短结论，需要时再展开依据", "全部场景", "本人设置"),
                ("demo-alex", "我尽量 / 可以试试 / We can try", "通常表示暂定，不是承诺", "组会", "Alex 本人确认（模拟）"),
            ]
            for s in seeds:
                c.execute("INSERT INTO preferences(owner,subject,phrase,meaning,scene,source,created_at) "
                          "VALUES(?,?,?,?,?,?,?)", (OWNER,) + s + (now,))


def list_contacts():
    with _conn() as c:
        rows = c.execute("SELECT * FROM contacts WHERE owner=? ORDER BY name", (OWNER,)).fetchall()
    return [dict(r, authorized=bool(r["authorized"])) for r in rows]


def get_contact(contact_id):
    with _conn() as c:
        r = c.execute("SELECT * FROM contacts WHERE owner=? AND contact_id=?", (OWNER, contact_id)).fetchone()
    return dict(r, authorized=bool(r["authorized"])) if r else None


def can_read(subject):
    if subject == SELF:
        return True
    contact = get_contact(subject)
    return bool(contact and contact["authorized"])


def list_prefs(subject):
    if not can_read(subject):
        raise PermissionError("未获得该联系人授权")
    with _conn() as c:
        rows = c.execute("SELECT * FROM preferences WHERE owner=? AND subject=? ORDER BY id",
                         (OWNER, subject)).fetchall()
    return [dict(r) for r in rows]


def add_pref(subject, phrase, meaning, scene, source):
    if not can_read(subject):
        raise PermissionError("未获得该联系人授权，不能保存")
    with _conn() as c:
        cur = c.execute("INSERT INTO preferences(owner,subject,phrase,meaning,scene,source,created_at) "
                        "VALUES(?,?,?,?,?,?,?)", (OWNER, subject, phrase, meaning, scene, source, time.time()))
        return cur.lastrowid


def delete_pref(pref_id):
    with _conn() as c:
        return c.execute("DELETE FROM preferences WHERE owner=? AND id=?", (OWNER, pref_id)).rowcount


def set_authorization(contact_id, authorized):
    with _conn() as c:
        c.execute("UPDATE contacts SET authorized=? WHERE owner=? AND contact_id=?",
                  (1 if authorized else 0, OWNER, contact_id))
        removed = 0
        if not authorized:  # 撤回授权：立即清除该联系人的全部记录
            removed = c.execute("DELETE FROM preferences WHERE owner=? AND subject=?",
                                (OWNER, contact_id)).rowcount
    return removed


def lookup(subject, text):
    """先按用户和档案主体过滤，再按短语匹配。未授权或陌生人返回空列表。"""
    if not subject or not can_read(subject):
        return []
    low = text.lower()
    hits = []
    for p in list_prefs(subject):
        variants = [v.strip().lower() for v in p["phrase"].split("/") if v.strip()]
        if any(v in low for v in variants):
            hits.append(p)
    return hits
