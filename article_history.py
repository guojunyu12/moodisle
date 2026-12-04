"""Saved article illustrations, backed by each account's existing completed jobs."""
import json
import re

import material_folders
import studio
from storage import ApiError, iso, write

MATCH_JOB = "json_type(result,'$.placements')='array'"


def not_found():
    return ApiError(404, '找不到这篇配图文章 / Article not found.')


def article_id(key):
    # Jobs accept caller-chosen request IDs. Hex keeps even "." and ".." safe in a URL.
    return key.encode('ascii').hex()


def title_for(article):
    text = next((line.strip().lstrip('#').strip() for line in article.splitlines() if line.strip()), '')
    return text[:80]


def recent(db, uid, offset, limit):
    total = db.execute(f'SELECT COUNT(*) FROM jobs WHERE uid=? AND {MATCH_JOB}', (uid,)).fetchone()[0]
    rows = db.execute(f"""
        SELECT request_id, created, json_extract(result, '$.mode') AS mode,
               coalesce(json_extract(result,'$.title'),substr(json_extract(result,'$.markdown'),1,150)) AS title,
               json_array_length(result,'$.placements') AS count
        FROM jobs WHERE uid=? AND {MATCH_JOB}
        ORDER BY created DESC,rowid DESC LIMIT ? OFFSET ?
    """, (uid, limit, offset))
    return {'items': [dict(id=article_id(row['request_id']), created=iso(row['created']), mode=row['mode'],
                           title=title_for(row['title'] or ''), count=row['count']) for row in rows],
            'total': total}


def candidate_ids(placement, line, images):
    current = placement['image']['id']
    query = line + ' ' + placement.get('mood', '')
    ranked = sorted(((studio.relevance(query, image), image['id']) for image in images if image['id'] != current),
                    key=lambda candidate: -candidate[0])
    return [current] + [image_id for score, image_id in ranked[:12] if score > 0]


def replacement(placement, images, used):
    ids = placement.get('candidate_ids', [])
    current = placement['image']['id']
    if current not in ids:
        return None
    pos = ids.index(current)
    return next((images[i] for i in ids[pos+1:] + ids[:pos] if i in images and i not in used), None)


def available_images(commercial, candidates=None):
    items = studio.catalog() if candidates is None else candidates
    return {item['id']: item for item in items if not commercial or item.get('commercial')}


def update_controls(data, images):
    used = {p['image']['id'] for p in data['placements']}
    for p in data['placements']:
        if data.get('folder_id'):
            p['candidate_ids'] = [i for i in p.get('candidate_ids', []) if i in images or i == p['image']['id']]
        p['can_replace'] = data['editable'] and replacement(p, images, used) is not None


def prepare(key, created, result, article, count, commercial, candidates=None):
    result.update(id=article_id(key), created=iso(created), article=article, count=count, commercial=commercial,
                  title=title_for(article if article is not None else result['markdown']), revision=1,
                  editable=article is not None)
    images = available_images(commercial, candidates)
    if article is not None:
        lines = article.splitlines()
        for placement in result['placements']:
            placement['candidate_ids'] = candidate_ids(placement, lines[placement['paragraph']], images.values())
    update_controls(result, images)
    return result


def strip_insertions(result, origin):
    text = result['markdown']
    start = 0
    for p in result['placements']:
        block = studio.markdown('', [dict(p, paragraph=0)], origin)
        at = text.find(block, start)
        while at >= 0 and len(text[:at].splitlines()) < p['paragraph'] + 1:
            at = text.find(block, at + len(block))
        if at < 0 or len(text[:at].splitlines()) != p['paragraph'] + 1:
            return None
        text = text[:at] + text[at+len(block):]
        start = at
    return text if studio.markdown(text, result['placements'], origin) == result['markdown'] else None


def recover_article(result, origin):
    # Old jobs kept only the rendered Markdown and placements. Remove our exact insertions
    # at their known line positions, and verify that rendering recovers every original byte.
    article = strip_insertions(result, origin)
    if article is not None or not result['placements']:
        return article
    # Site domain or mount path may have changed. Read the old origin from its saved link.
    src = result['placements'][0]['image']['src']
    for older in dict.fromkeys(re.findall(r'\]\((https?://[^\s()]+?)' + re.escape(src) + r'\)', result['markdown'])):
        if older != origin:
            article = strip_insertions(result, older)
            if article is not None:
                return article
    return None


def load(db, uid, key, origin):
    row = db.execute(f'SELECT created,result FROM jobs WHERE uid=? AND request_id=? AND {MATCH_JOB}',
                     (uid, key)).fetchone()
    if not row:
        raise not_found()
    data = json.loads(row['result'])
    if 'revision' not in data:
        placements = data['placements']
        # Legacy jobs did not store the filter. Keep the stricter filter whenever it could have been on.
        return prepare(key, row['created'], data, recover_article(data, origin), max(1, len(placements)),
                       all(p['image'].get('commercial') for p in placements))
    update_controls(data, current_images(db, uid, data))
    return data


def current_images(db, uid, data):
    candidates = material_folders.images(db, uid, data['folder_id']) if data.get('folder_id') else None
    return available_images(data['commercial'], candidates)


def edit(db, uid, key, origin, change):
    revision = change.get('revision')
    paragraph = change.get('paragraph')
    action = change.get('action')
    if type(revision) is not int or type(paragraph) is not int or action not in ('replace', 'remove'):
        raise ApiError(400, '无效的文章编辑 / Invalid article edit.')
    # Candidate ranking for a legacy job and catalog reads happen outside the SQLite write lock.
    data = load(db, uid, key, origin)
    if not data['editable'] or revision != data['revision']:
        raise ApiError(409, '请重新打开最新配图结果 / Reopen the current article.')
    placement = next((p for p in data['placements'] if p['paragraph'] == paragraph), None)
    if placement is None:
        raise ApiError(400, '该段没有配图 / No image at that paragraph.')
    images = current_images(db, uid, data)
    if action == 'replace':
        used = {p['image']['id'] for p in data['placements']}
        image = replacement(placement, images, used)
        if not image:
            raise ApiError(409, '该段暂无其他合适的图片 / No alternative image for this paragraph.')
        placement['image'] = image
        # The explanation provided by the model described the previous image.
        placement.pop('reason', None)
        placement.pop('mood', None)
    else:
        data['placements'].remove(placement)
    data['markdown'] = studio.markdown(data['article'], data['placements'], origin)
    data['revision'] += 1
    update_controls(data, images)
    with write(db):
        if action == 'replace' and data.get('folder_id') and image['id'] not in current_images(db, uid, data):
            raise ApiError(409, '素材夹已更改，请刷新结果 / The folder changed. Refresh the article.')
        updated = db.execute(f"""UPDATE jobs SET result=? WHERE uid=? AND request_id=? AND {MATCH_JOB}
                                 AND coalesce(json_extract(result,'$.revision'),1)=?""",
                             (json.dumps(data, ensure_ascii=False), uid, key, revision))
        if not updated.rowcount:
            raise ApiError(409, '文章已修改或删除，请刷新 / Article changed or deleted. Refresh to continue.')
    return data


def delete(db, uid, key):
    # Keep a non-null completion marker so deleting the private content cannot refund quota or replay the job.
    with write(db):
        removed = db.execute(f"""UPDATE jobs SET result='{{"deleted":true}}' WHERE uid=? AND request_id=?
                                 AND ({MATCH_JOB} OR result='{{"deleted":true}}')""", (uid, key))
        if not removed.rowcount:
            raise not_found()
    return {'deleted': True}
