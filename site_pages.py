"""Public website metadata and crawler documents. No account or private-media lookup."""
from functools import lru_cache
from html import escape
import json
import re
from urllib.parse import quote, urlsplit

import source_guides
from storage import PUBLIC
from studio import catalog, public_aliases

PAGES = {
    'about': ('关于梗屿', 'About Moodisle'),
    '': ('表情包工作室', 'Reaction sticker studio'), 'memes': ('表情包大全', 'Sticker library'),
    'search': ('搜索表情包', 'Search stickers'), 'trending': ('热梗榜', 'Trending reactions'),
    'match': ('文章配图', 'Illustrate an article'), 'generate': ('表情工作室', 'Sticker maker'),
    'pricing': ('账户权益', 'Account benefits'), 'guides': ('使用指南', 'User guides'),
    'licensing': ('素材授权', 'Image licenses'), 'dmca': ('版权与下架', 'Rights and takedown'),
    'terms': ('服务说明', 'Service terms'), 'privacy': ('隐私与数据', 'Privacy'),
    'refund': ('付款与退款', 'Payments and refunds'), 'contact': ('联系我们', 'Contact'),
}
PRIVATE = ('login', 'dashboard', 'library')
THEMES = {'animals','school','greetings','love','food','holidays','tech','cn-memes'}
SLUG = re.compile(r'^[a-zA-Z0-9_-]+$')


def locale_path(path, lang):
    return ('/zh' + path.rstrip('/')) if lang == 'zh' else path


def guide_records():
    return read_json(PUBLIC / 'guide-library.json', [])


def read_json(file, default):
    if not file.is_file():
        return default
    return cached_json(file, file.stat().st_mtime_ns)


@lru_cache(maxsize=4)
def cached_json(file, modified):
    return json.loads(file.read_text(encoding='utf8'))


def category_ids(items):
    groups = THEMES | {item['category'] for item in items if item.get('category')}
    # The reference shelves are shared with the browser's curated collections.
    file = PUBLIC / 'reference-collections.js'
    if file.is_file():
        source = file.read_text(encoding='utf8')
        for name in ('referenceCollections','directoryThemes'):
            rows = source.partition('export const '+name+' = [')[2].partition('\n];')[0]
            groups.update(re.findall(r'''(?m)^\s*\[\s*["']([a-z0-9-]+)["']\s*,\s*["']''', rows))
    return groups


_index_cache = None

def public_index():
    global _index_cache
    rows = catalog()
    cached = _index_cache
    if cached is not None and cached[0] is rows:
        return cached[1]
    items = [item for item in rows if SLUG.fullmatch(item.get('id','')) and
             not item['id'].startswith('work-') and item.get('src','').startswith('/assets/')]
    lookup = {item['id']:item for item in items}
    for item in items:
        for alias in public_aliases(item):
            lookup.setdefault(alias,item)
    tags = {lang:public_tags(items,lang) for lang in ('en','zh')}
    index = (items, lookup, tags)
    _index_cache = (rows, index)
    return index

def public_items():
    return public_index()[0]

def public_tags(items, lang):
    key = 'tags_en' if lang == 'en' else 'tags'
    return {tag for item in items for tag in item.get(key,[]) if isinstance(tag,str) and tag and '/' not in tag}

SITEMAP_LIMIT = 50000

def sitemap(origin, part=None):
    items, _, tags = public_index()
    routes = {'/' + name for name in PAGES}
    routes.update('/meme/' + item['id'] for item in items)
    routes.update('/c/' + quote(group, safe='') for group in category_ids(items))
    routes.update('/guides/' + quote(guide['slug'], safe='') for guide in guide_records())
    urls = []
    for lang in ('en','zh'):
        localized = routes | {'/tag/' + quote(tag, safe='') for tag in tags[lang]}
        urls.extend(origin + locale_path(path,lang) for path in sorted(localized))
    count = (len(urls)+SITEMAP_LIMIT-1)//SITEMAP_LIMIT
    envelope = '<?xml version="1.0" encoding="UTF-8"?>\n'
    namespace = ' xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
    if part is None and count > 1:
        shards = [f'<sitemap><loc>{escape(origin)}/sitemap/{i}.xml</loc></sitemap>' for i in range(count)]
        return (envelope+'<sitemapindex'+namespace+'>'+''.join(shards)+'</sitemapindex>').encode()
    if part is not None:
        if not 0 <= part < count: return None
        urls = urls[part*SITEMAP_LIMIT:(part+1)*SITEMAP_LIMIT]
    return (envelope+'<urlset'+namespace+'>'+''.join('<url><loc>'+escape(url)+'</loc></url>' for url in urls)+'</urlset>').encode()

def robots(origin):
    mount = urlsplit(origin).path.rstrip('/')
    flags = ['/api/', '/media/']
    for prefix in ('', '/zh', '/en'):
        flags.extend(prefix + '/' + path for path in (*PRIVATE,'meme/work-'))
    return ('User-agent: *\n' + ''.join('Disallow: ' + mount + path + '\n' for path in flags)
            + 'Sitemap: ' + origin + '/sitemap.xml\n').encode()


def document(route, origin, known_pending=False):
    parts = route.strip('/').split('/')
    lang = parts.pop(0) if parts and parts[0] in ('zh','en') else 'en'
    section = parts[0] if parts else ''
    term = parts[1] if len(parts) == 2 else ''
    zh = lang == 'zh'
    title = '我的账户' if zh else 'My account'
    description = '搜索表情包、收藏喜欢的图片，给文章配图或制作自己的表情。' if zh else 'Find reactions, save your favorites, illustrate an article or make your own sticker.'
    canonical = '/' + '/'.join(quote(part,safe='') for part in parts)
    private = section in PRIVATE or (section == 'meme' and term.startswith('work-'))
    status = 200
    image = None
    alternates = True
    if not private:
        if len(parts) <= 1 and section in PAGES:
            title = PAGES[section][0 if zh else 1]
        elif section == 'meme' and term:
            item = public_index()[1].get(term)
            if item:
                canonical = '/meme/' + quote(item['id'],safe='')
                suffix = '' if zh else '_en'
                title = item.get('title'+suffix) or item['title']
                description = item.get('scene'+suffix) or item.get('alt'+suffix) or title
                image = item
            elif known_pending:
                if known_pending in ('gone','unavailable'):
                    title='原图暂不可用' if zh else 'Original image unavailable'
                    status=410 if known_pending=='gone' else 200
                    private=True
                else:
                    title='原图同步中' if zh else 'Image sync in progress'
                    status=202
            else:
                status = 404
        elif section == 'guides' and term:
            guide = next((g for g in guide_records() if term == g['slug']), None)
            if guide is None:
                archive = read_json(PUBLIC / 'guide-archive.json', [])
                guide = next((g for g in archive if term == g['slug'] or term in g.get('aliases',[])), None)
            source = source_guides.metadata(lang,term) if not guide or term != guide['slug'] else None
            if source:
                title = source['title'] or term
                alternates = source['has_counterpart']
            elif guide:
                canonical = '/guides/' + quote(guide['slug'],safe='')
                title = (guide.get('title') or [term,term])[0 if zh else 1]
                if guide.get('advice'):
                    description = guide['advice'][0 if zh else 1]
            else:
                status = 404
        elif section == 'c' and term in category_ids(public_items()):
            title = term + (' · 表情分类' if zh else ' · Sticker collection')
        elif section == 'tag' and term:
            tags = public_index()[2]
            if term in tags[lang] or term in tags['en' if zh else 'zh']:
                title = term + ('表情包' if zh else ' stickers')
                alternates = False
            else:
                # Searches for new tags stay usable without indexing arbitrary user text.
                private = True
        else:
            status = 404
    metadata = []
    def meta(key,value,kind='name'):
        metadata.append(f'<meta {kind}="{key}" content="{escape(str(value),quote=True)}">')
    mount = urlsplit(origin).path.rstrip('/')
    meta('app-base',mount)
    if private or status != 200:
        meta('robots','noindex, nofollow')
        if status == 404:
            title = '页面不存在' if zh else 'Page not found'
    else:
        url = origin + locale_path(canonical,lang)
        metadata.append(f'<link rel="canonical" href="{escape(url,quote=True)}">')
        if alternates:
            for code in ('en','zh'):
                target = origin + locale_path(canonical,code)
                metadata.append(f'<link rel="alternate" hreflang="{code}" href="{escape(target,quote=True)}">')
        meta('og:type','website','property')
        meta('og:site_name','Moodisle','property')
        meta('og:locale','zh_CN' if zh else 'en_US','property')
        meta('og:title',title,'property')
        meta('og:description',description,'property')
        meta('og:url',url,'property')
        if image:
            src = origin + quote(image['src'],safe='/')
            meta('og:image',src,'property')
            meta('og:image:alt',image.get('alt' if zh else 'alt_en') or title,'property')
            for key in ('width','height'):
                if image.get(key):
                    meta('og:image:'+key,image[key],'property')
            meta('twitter:card','summary_large_image')
            meta('twitter:image',src)
            meta('twitter:title',title)
            meta('twitter:description',description)
    meta('description',description)
    metadata.append('<title>'+escape(title)+' · Moodisle</title>')
    page = (PUBLIC / 'index.html').read_text(encoding='utf8')
    if mount:
        prefix = escape(mount,quote=True)
        page = page.replace('href="/','href="'+prefix+'/').replace('src="/','src="'+prefix+'/')
    page = page.replace('<html lang="zh-CN">','<html lang="'+('zh-CN' if zh else 'en')+'">',1)
    page = re.sub(r'<meta\s+name="description"[^>]*>\s*<title>[^<]*</title>',lambda _: '\n    '.join(metadata),page,count=1)
    if image:
        alt = image.get('alt' if zh else 'alt_en') or title
        fallback = ('<noscript><style>.loading{display:none}</style><article><h1>'+escape(title)+'</h1><p>'
                    +escape(description)+'</p><img style="max-width:100%;height:auto" src="'+escape(mount+quote(image['src'],safe='/'))
                    +'" alt="'+escape(alt,quote=True)+'"></article></noscript>')
        page = page.replace('</main>',fallback+'</main>',1)
    return page.encode(),status
