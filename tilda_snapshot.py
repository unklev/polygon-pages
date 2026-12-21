#!/usr/bin/env python3
"""Снимок страниц Тильды для переезда с Тильды.

Скачивает готовые страницы thepolygon.ru (главная, «Организаторам», политика, 404) и все файлы,
которые они берут с серверов Тильды (стили, скрипты, картинки, шрифты), в папку tilda/:

    tilda/pages/index.html, organizers.html, privacy.html, 404.html
    tilda/assets/<хост>/<путь>     — копии файлов tildacdn
    tilda/manifest.json            — что и откуда скачано

Адреса файлов в HTML заменяются на /assets/tilda/…, в CSS — на относительные.
Адреса turniry.thepolygon.ru и thepolygon.ru не трогаем: их подставляет build.py под нужный домен.
Счётчик статистики Тильды убирается; форма заявки и загрузка афиши переводятся на наш обработчик
(/assets/forms.js, отправка в Apps Script).

Запуск: python tilda_snapshot.py  (нужен интернет; в репозитории — workflow «Снимок Тильды»).
"""
import gzip
import hashlib
import json
import os
import posixpath
import re
import shutil
import sys
import time
import urllib.request
from urllib.parse import urljoin, urlparse

# технический адрес проекта на Тильде: thepolygon.ru теперь смотрит на наш сайт в Яндексе
SRC = os.environ.get('TILDA_SITE', 'https://project11459881.tilda.ws').rstrip('/')
OUT = os.environ.get('TILDA_OUT', 'tilda')
PAGES = {'/': 'index.html', '/organizers': 'organizers.html', '/privacy': 'privacy.html', '/404': '404.html'}
HOSTS = ('static.tildacdn.com', 'thb.tildacdn.com', 'optim.tildacdn.com', 'ws.tildacdn.com')
# файлы Тильды, которые на нашем хостинге не нужны или не работают
DROP_SCRIPTS = re.compile(r'<script[^>]*src="[^"]*(tilda-stat-|tilda-events-|neo\.tildaapi\.com|tilda-fallback-)[^"]*"[^>]*>\s*</script>', re.I)
UA = 'Mozilla/5.0 (compatible; polygon-snapshot/1.0; +https://thepolygon.ru)'
URL_RE = re.compile(r'https?://(?:%s)/[^"\'\s)<>\\]+' % '|'.join(re.escape(h) for h in HOSTS), re.I)
CSS_URL_RE = re.compile(r'url\(\s*([\'"]?)([^\'")]+)\1\s*\)', re.I)

done = {}      # исходный адрес → локальный путь от корня сайта (/assets/tilda/…)
failed = []


def unzip(data):
    """CDN Тильды иногда отдаёт файлы сжатыми (gzip) даже без запроса — распаковываем."""
    if data[:2] == b'\x1f\x8b':
        try:
            return gzip.decompress(data)
        except Exception:  # noqa
            pass
    return data


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, unzip(r.read()), r.headers.get('Content-Type', '')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 404, unzip(e.read()), e.headers.get('Content-Type', '')
            err = e
        except Exception as e:  # noqa
            err = e
        time.sleep(2 * (i + 1))
    raise RuntimeError('%s: %s' % (url, err))


def local_path(url):
    """https://static.tildacdn.com/tild…/photo.svg?x=1 → /assets/tilda/static.tildacdn.com/tild…/photo.svg"""
    u = urlparse(url)
    path = u.path
    if path.endswith('/') or not posixpath.basename(path):
        path += 'index'
    if u.query and not path.endswith(('.css', '.js')):
        # у thb.tildacdn.com размер в пути, у остальных query не влияет на файл; на всякий случай различаем
        stem, ext = posixpath.splitext(path)
        path = '%s-%s%s' % (stem, hashlib.sha1(u.query.encode()).hexdigest()[:8], ext)
    return '/assets/tilda/%s%s' % (u.netloc.lower(), path)


def save(rel, data):
    full = os.path.join(OUT, 'assets', rel[len('/assets/tilda/'):])
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, 'wb') as f:
        f.write(data)


def fetch_asset(url):
    url = url.replace('&amp;', '&')
    if url in done:
        return done[url]
    rel = local_path(url)
    done[url] = rel
    try:
        st, data, ctype = get(url)
    except Exception as e:  # noqa
        failed.append(str(e))
        done[url] = url  # оставляем исходный адрес
        return url
    if st != 200:
        failed.append('%s: HTTP %s' % (url, st))
        done[url] = url
        return url
    if rel.endswith('.css') or 'text/css' in ctype:
        data = fix_css(data.decode('utf-8', 'replace'), url, rel).encode('utf-8')
    save(rel, data)
    return rel


def fix_css(css, base_url, rel):
    """Скачивает всё, на что ссылается CSS (картинки, шрифты, @import), и делает пути относительными."""
    def sub(m):
        q, u = m.group(1), m.group(2).strip()
        if u.startswith('data:') or u.startswith('#'):
            return m.group(0)
        absu = urljoin(base_url, u)
        if urlparse(absu).netloc.lower() not in HOSTS:
            return m.group(0)
        loc = fetch_asset(absu)
        if loc.startswith('http'):
            return m.group(0)
        return 'url(%s%s%s)' % (q, posixpath.relpath(loc, posixpath.dirname(rel)), q)
    css = CSS_URL_RE.sub(sub, css)
    css = re.sub(r'@import\s+([\'"])([^\'"]+)\1', lambda m: '@import %s%s%s' % (m.group(1), posixpath.relpath(fetch_asset(urljoin(base_url, m.group(2))), posixpath.dirname(rel)) if urlparse(urljoin(base_url, m.group(2))).netloc.lower() in HOSTS else m.group(2), m.group(1)), css)
    return css


UPWIDGET_RE = re.compile(r'<div class="t-upwidget"[^>]*>\s*<input[^>]*?name="([^"]+)"[^>]*>\s*<script[^>]*tilda-upwidget[^>]*>\s*</script>\s*</div>', re.S)


def fix_html(html):
    html = DROP_SCRIPTS.sub('', html)
    # загрузка афиши через виджет Тильды → обычное поле файла (отправляет наш forms.js)
    html = UPWIDGET_RE.sub(lambda m: '<div class="t-upwidget pg-file"><input type="file" class="t-input pg-file-input" name="%s" '
                                     'accept="image/*,.svg" style="padding:10px 0;height:auto"></div>' % m.group(1), html)
    # inline-стили с url(...) внутри HTML
    def sub_style(m):
        absu = m.group(0).replace('&amp;', '&')
        loc = fetch_asset(absu)
        return loc
    html = URL_RE.sub(sub_style, html)
    # наш обработчик форм — последним скриптом
    html = html.replace('</body>', '<script src="/assets/forms.js" defer></script></body>', 1)
    return html


# Скрипты Тильды подгружают библиотеки сами: "https://static.tildacdn."+зона()+"/js/<имя>.min.js".
# Переводим такие адреса на наши копии и докачиваем все упомянутые библиотеки.
DYN_RE = re.compile(r'"https://static\.tildacdn\."\+[\w$.]+\(\)\+')
LIB_RE = re.compile(r'(tilda-[a-z0-9-]+-\d\.\d+\.min\.(?:js|css))')
FILE_RE = re.compile(r'["\']/((?:lib|js|css)/[\w./-]+\.(?:png|svg|gif|js|css))')
# статистика, ошибки и замеры скорости уходят на серверы Тильды — заменяем пустышками
STUBS = {'tilda-stat-1.0.min.js': 'window.tildastat=function(){};',
         'tilda-events-1.0.min.js': '', 'tilda-errors-1.0.min.js': '', 'tilda-performance-1.0.min.js': ''}
LOCAL = '/assets/tilda/static.tildacdn.com'


def fix_libs():
    root = os.path.join(OUT, 'assets', 'static.tildacdn.com')
    seen = set()
    for _ in range(3):  # докачанные библиотеки тоже могут что-то подгружать
        want = set()
        for d, _, fs in os.walk(root):
            for fn in fs:
                if not fn.endswith('.js'):
                    continue
                path = os.path.join(d, fn)
                js = open(path, encoding='utf-8', errors='replace').read()
                want.update(LIB_RE.findall(js))
                for m in DYN_RE.finditer(js):
                    fm = FILE_RE.match(js[m.end():])
                    if fm:
                        want.add(fm.group(1))
                new = DYN_RE.sub('"' + LOCAL + '"+', js)
                if new != js:
                    with open(path, 'w', encoding='utf-8') as f:
                        f.write(new)
        todo = sorted(w for w in want - seen)
        if not todo:
            break
        for w in todo:
            seen.add(w)
            rel = w if '/' in w else (('css/' if w.endswith('.css') else 'js/') + w)
            if not os.path.exists(os.path.join(root, rel)):
                fetch_asset('https://static.tildacdn.com/' + rel)
    for name, body in STUBS.items():
        full = os.path.join(root, 'js', name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8') as f:
            f.write(body)


def refix():
    """Тильда не отдаёт страницы (защита от ботов) — чиним уже сохранённый снимок: распаковываем сжатые
    файлы, убираем статистику, докачиваем библиотеки. Страницы и картинки остаются прежними."""
    mpath = os.path.join(OUT, 'manifest.json')
    manifest = json.load(open(mpath, encoding='utf-8'))
    done.update(manifest.get('map') or {})
    n = 0
    for d, _, fs in os.walk(os.path.join(OUT, 'assets')):
        for fn in fs:
            full = os.path.join(d, fn)
            data = open(full, 'rb').read()
            if data[:2] == b'\x1f\x8b':
                with open(full, 'wb') as f:
                    f.write(unzip(data))
                n += 1
    for name in os.listdir(os.path.join(OUT, 'pages')):
        full = os.path.join(OUT, 'pages', name)
        html = open(full, encoding='utf-8').read()
        new = re.sub(r'<script[^>]*src="[^"]*(tilda-stat-|tilda-events-)[^"]*"[^>]*>\s*</script>', '', html)
        if new != html:
            with open(full, 'w', encoding='utf-8') as f:
                f.write(new)
    fix_libs()
    manifest['refixed'] = time.strftime('%Y-%m-%d %H:%M:%S')
    manifest['assets'] = sum(1 for v in done.values() if not v.startswith('http'))
    manifest['failed'] = (manifest.get('failed') or []) + failed
    manifest['map'] = {k: v for k, v in sorted(done.items())}
    with open(mpath, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print('Снимок исправлен: распаковано %d файлов, библиотек всего %d, ошибок %d' % (n, manifest['assets'], len(failed)))
    for x in failed[:30]:
        print('  ', x)


def main():
    pages = {}
    for path, name in PAGES.items():
        try:
            pages[path] = get(SRC + path)
        except Exception as e:  # noqa
            pages = None
            print('!! Тильда не отдала %s: %s' % (path, e))
            break
    if pages is None:
        if os.path.exists(os.path.join(OUT, 'manifest.json')):
            return refix()
        sys.exit('Тильда недоступна, а прежнего снимка нет')
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(os.path.join(OUT, 'pages'), exist_ok=True)
    manifest = {'source': SRC, 'date': time.strftime('%Y-%m-%d %H:%M:%S'), 'pages': {}, 'assets': 0, 'failed': []}
    for path, name in PAGES.items():
        st, data, _ = pages[path]
        if b'/assets/tilda/' in data:  # домен уже смотрит на наш сайт, а не на Тильду
            sys.exit('По адресу %s уже наша копия, а не Тильда — задайте TILDA_SITE (адрес проекта на tilda.ws)' % (SRC + path))
        if st not in (200, 404) or b'<html' not in data[:2000].lower() and b'<!doctype' not in data[:200].lower():
            print('!! %s: HTTP %s' % (path, st))
            continue
        html = fix_html(data.decode('utf-8', 'replace'))
        with open(os.path.join(OUT, 'pages', name), 'w', encoding='utf-8') as f:
            f.write(html)
        manifest['pages'][path] = {'file': name, 'status': st, 'bytes': len(html)}
        print('%-12s → pages/%s (%d КБ)' % (path, name, len(html) // 1024))
    fix_libs()
    try:  # значок сайта
        st, data, _ = get(SRC + '/favicon.ico')
        if st == 200 and data:
            with open(os.path.join(OUT, 'favicon.ico'), 'wb') as f:
                f.write(data)
    except Exception as e:  # noqa
        failed.append('favicon: %s' % e)
    manifest['assets'] = sum(1 for v in done.values() if not v.startswith('http'))
    manifest['failed'] = failed
    manifest['map'] = {k: v for k, v in sorted(done.items())}
    with open(os.path.join(OUT, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print('Файлов скачано: %d, ошибок: %d' % (manifest['assets'], len(failed)))
    for x in failed[:30]:
        print('  ', x)
    if not manifest['pages'].get('/'):
        sys.exit('Главная не скачалась')


if __name__ == '__main__':
    main()
