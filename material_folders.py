"""Private, account-scoped folders of favorited public catalog images."""
import re
import secrets
import sqlite3

import studio
from storage import ApiError, write


def not_found():
    return ApiError(404, '找不到这个素材夹 / Folder not found.')


def folder(db, uid, folder_id):
    row = db.execute('SELECT id,name FROM material_folders WHERE uid=? AND id=?', (uid, folder_id)).fetchone()
    if not row:
        raise not_found()
    return dict(row)


def images(db, uid, folder_id):
    rows = db.execute('SELECT item FROM folder_items WHERE uid=? AND folder_id=? ORDER BY rowid DESC', (uid, folder_id))
    return [image for row in rows if (image := studio.public_item(row['item']))]


def list_folders(db, uid, item_id=None):
    result = {}
    for row in db.execute('''SELECT f.id,f.name,m.item FROM material_folders f
                             LEFT JOIN folder_items m ON f.uid=m.uid AND f.id=m.folder_id
                             WHERE f.uid=? ORDER BY f.rowid DESC''', (uid,)):
        entry = result.setdefault(row['id'], dict(id=row['id'], name=row['name'], count=0, commercial_count=0))
        if item_id:
            entry['contains_item'] = entry.get('contains_item', False) or row['item'] == item_id
        if row['item'] and (image := studio.public_item(row['item'])):
            entry['count'] += 1
            entry['commercial_count'] += bool(image.get('commercial'))
    return {'items': list(result.values())}


def save_name(db, uid, folder_id, name, creating):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
        raise ApiError(400, '请输入 1 至 60 字的素材夹名称 / Enter a folder name of 1 to 60 characters.')
    try:
        if creating:
            db.execute('INSERT INTO material_folders(uid,id,name) VALUES(?,?,?)', (uid, folder_id, name.strip()))
        else:
            db.execute('UPDATE material_folders SET name=? WHERE uid=? AND id=?', (name.strip(), uid, folder_id))
    except sqlite3.IntegrityError:
        raise ApiError(409, '已有同名素材夹 / A folder with that name already exists.')
    return folder(db, uid, folder_id)


def add_item(db, uid, folder_id, item_id):
    item = studio.public_item(item_id) if isinstance(item_id, str) else None
    if not item or not db.execute('SELECT 1 FROM favorites WHERE uid=? AND item=?', (uid, item['id'])).fetchone():
        raise ApiError(400, '请先收藏这张公共图片 / Save this public image to your favorites first.')
    db.execute('INSERT OR IGNORE INTO folder_items(uid,folder_id,item) VALUES(?,?,?)', (uid, folder_id, item['id']))


def dispatch(web):
    uid, db, verb = web.require_user(), web.db, web.command
    owner = web.headers.get('X-Moodisle-Folder-Owner')
    if owner is not None and owner != str(uid):
        raise ApiError(409, '登录账号已切换，请刷新页面 / Your account has changed. Refresh this page.')
    if web.route == '/api/folders':
        if verb in ('GET', 'HEAD'):
            return list_folders(db, uid, web.query.get('item'))
        if verb == 'POST':
            body = web.body()
            name = body.get('name')
            with write(db):
                if isinstance(name, str) and isinstance(body.get('item'), str):
                    # A lost response may cause a successful create-and-file to be retried.
                    saved = db.execute('''SELECT f.id,f.name FROM material_folders f JOIN folder_items m
                        ON m.uid=f.uid AND m.folder_id=f.id WHERE f.uid=? AND f.name=? COLLATE NOCASE AND m.item=?''',
                        (uid, name.strip(), body['item'])).fetchone()
                    if saved:
                        return dict(saved)
                created = save_name(db, uid, secrets.token_hex(12), name, True)
                if 'item' in body:
                    add_item(db, uid, created['id'], body['item'])
                return created
        raise not_found()
    route = re.fullmatch(r'/api/folders/([a-f0-9]{24})(/items(?:/([^/]+))?)?', web.route)
    if not route:
        raise not_found()
    folder_id, member_path, item_id = route.groups()
    if verb in ('GET', 'HEAD') and not member_path:
        return {**folder(db, uid, folder_id), 'items': images(db, uid, folder_id)}
    body = web.body() if verb == 'POST' else {}
    with write(db):
        folder(db, uid, folder_id)
        if not member_path and verb == 'POST':
            return save_name(db, uid, folder_id, body.get('name'), False)
        if not member_path and verb == 'DELETE':
            db.execute('DELETE FROM material_folders WHERE uid=? AND id=?', (uid, folder_id))
            return {'deleted': True}
        if member_path and not item_id and verb == 'POST':
            add_item(db, uid, folder_id, body.get('id'))
            return {'added': True}
        if item_id and verb == 'DELETE':
            db.execute('DELETE FROM folder_items WHERE uid=? AND folder_id=? AND item=?', (uid, folder_id, item_id))
            return {'removed': True}
        raise not_found()
