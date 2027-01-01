#!/usr/bin/env python3
"""
Полигон — генератор страниц турниров.

Берёт лист «Турниры» (опубликованный CSV Google-таблицы) и собирает статический сайт:
  /t/<ID>/            — страница турнира (+ event.ics для календаря)
  /goroda/<город>/    — турниры города
  /uroven/<уровень>/  — турниры по уровню (новички, дети, мастера…)
  /vid/<вид спорта>/  — кроссфит, ФМ, ГТО, фитнес-гонки, тяжёлая атлетика
  /org/<организатор>/ — все турниры клуба; /story/<ID>.png — картинка для сторис
  /za-rubezhom/, /arhiv/, sitemap.xml, robots.txt, 404.html

Запуск:  python build.py                  — данные из таблицы
         python build.py sample_data.csv  — данные из локального файла
Только стандартная библиотека Python 3.9+.
"""
import csv
import hashlib
import datetime as dt
import html
import io
import json
import math
import os
import re
import shutil
import urllib.parse
import sys
import urllib.request
from collections import defaultdict
from urllib.parse import urlparse, quote

try:
    from zoneinfo import ZoneInfo
    TODAY = dt.datetime.now(ZoneInfo('Europe/Moscow')).date()
except Exception:  # pragma: no cover
    TODAY = dt.date.today()

# ---------------- настройки ----------------
CSV_URLS = [
    os.environ.get('POLYGON_CSV') or 'https://docs.google.com/spreadsheets/d/e/2PACX-1vQTaWxY5CS4Qy09NeHkrXgBYRvDGADHAxi8s20EQuMDsv34u_D8TbSDJ0PhzD8BTwYUbiD7E96LdgeY/pub?gid=769382050&single=true&output=csv',
    # запасной источник: та же таблица через Apps Script
    'https://script.google.com/macros/s/AKfycbyGgRhjg6cIgroXVK4XWciZ-jAIpkbPZv9iB4nMYm0eYRG1O1Jdfd63bM8dzRZuonLYrQ/exec?csv=1',
]
# Яндекс Метрика (тот же счётчик, что на thepolygon.ru) и цели по кликам: data-goal="…" на ссылках
METRIKA_ID = '99804825'
METRIKA_JS = ('<script>(function(m,e,t,r,i,k,a){m[i]=m[i]||function(){(m[i].a=m[i].a||[]).push(arguments)};m[i].l=1*new Date();'
              'for(var j=0;j<document.scripts.length;j++){if(document.scripts[j].src===r){return;}}'
              'k=e.createElement(t),a=e.getElementsByTagName(t)[0],k.async=1,k.src=r,a.parentNode.insertBefore(k,a)})'
              '(window,document,"script","https://mc.yandex.ru/metrika/tag.js","ym");'
              'ym(' + METRIKA_ID + ',"init",{clickmap:true,trackLinks:true,accurateTrackBounce:true});'
              'document.addEventListener("click",function(ev){var a=ev.target.closest&&ev.target.closest("[data-goal]");'
              'if(a&&window.ym)ym(' + METRIKA_ID + ',"reachGoal",a.getAttribute("data-goal"));},true);</script>'
              '<noscript><div><img src="https://mc.yandex.ru/watch/' + METRIKA_ID + '" style="position:absolute;left:-9999px" alt=""></div></noscript>') if METRIKA_ID else ''

# Подтверждение прав в Яндекс Вебмастере / Google Search Console (метатеги на всех страницах)
VERIFY = {'yandex-verification': '39d51cf908f446ab'}
VERIFY_META = ''.join('<meta name="%s" content="%s">' % kv for kv in VERIFY.items())
SITE = (os.environ.get('POLYGON_PAGES_URL') or 'https://turniry.thepolygon.ru').rstrip('/')
MAIN = 'https://thepolygon.ru/'
# Режим «сайт без Тильды»: главная, «Организаторам», политика и 404 берутся из снимка tilda/ (tilda_snapshot.py),
# каталог турниров переезжает с корня на /turniry/, все адреса — на одном домене SITE.
ROOT = os.environ.get('POLYGON_ROOT') == '1'
NOINDEX = os.environ.get('POLYGON_NOINDEX') == '1'  # тестовая копия: закрыть от поисковиков
TILDA_DIR = os.environ.get('POLYGON_TILDA') or 'tilda'
CAT = '/turniry/' if ROOT else '/'
if ROOT:
    MAIN = SITE + '/'
TG = 'https://t.me/thepolygonnews'
# веб-приложение Apps Script: принимает ссылки на результаты от посетителей
BOT = 'polygoncalendarbot'  # бот напоминаний о дедлайнах
EXEC_URL = 'https://script.google.com/macros/s/AKfycbyGgRhjg6cIgroXVK4XWciZ-jAIpkbPZv9iB4nMYm0eYRG1O1Jdfd63bM8dzRZuonLYrQ/exec'
OUT = os.environ.get('POLYGON_OUT') or 'public'
BRAND = 'Полигон'

MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']
MONTHS_NOM = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
WEEKDAYS = ['понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота', 'воскресенье']

SPORTS = {  # значение в таблице → (адрес, заголовок, в родительном падеже для «турниры по …»)
    'Кроссфит': ('krossfit', 'Кроссфит', 'кроссфиту'),
    'Функциональное многоборье': ('funkcionalnoe-mnogobore', 'Функциональное многоборье', 'функциональному многоборью'),
    'Многоборье ГТО': ('gto', 'Многоборье ГТО', 'многоборью ГТО'),
    'Фитнес-гонка': ('fitnes-gonki', 'Фитнес-гонки', 'фитнес-гонкам'),
    'Тяжёлая атлетика': ('tyazhelaya-atletika', 'Тяжёлая атлетика', 'тяжёлой атлетике'),
}
# заглушка миниатюры для турниров без афиши: класс цвета и сокращение вида спорта
SPORT_BADGE = {'Кроссфит': ('cf', 'КФ'), 'Функциональное многоборье': ('fm', 'ФМ'), 'Многоборье ГТО': ('gto', 'ГТО'),
               'Фитнес-гонка': ('fr', 'ФГ'), 'Тяжёлая атлетика': ('ta', 'ТА')}
LEVELS = {
    'Новички': ('novichki', 'Турниры для новичков', 'Первые старты: базовые движения, умеренные веса, без сложной гимнастики.'),
    'Любители': ('lyubiteli', 'Турниры для любителей', 'Scaled и Intermediate: есть соревновательный опыт, подтягивания, двойные прыжки, штанга средних весов.'),
    'RX/Профи': ('rx', 'Турниры RX и для профи', 'Полный арсенал: выходы силой, ходьба на руках, тяжёлая штанга.'),
    'Элита': ('elita', 'Элитные турниры', 'Сильнейшие атлеты, часто с отбором и денежным призовым фондом.'),
    'Мастера': ('mastera', 'Турниры для мастеров 35+', 'Отдельный зачёт по возрасту: Masters 35+, 40+ и старше.'),
    'Дети и подростки': ('deti', 'Детские и юношеские соревнования', 'Возрастные группы по году рождения, обычно от 5 до 17 лет.'),
}
COLS = {'id': 'ID', 'title': 'Название', 'start': 'Дата начала', 'end': 'Дата окончания', 'qs': 'Онлайн-отбор с',
        'qe': 'Онлайн-отбор до', 'city': 'Город', 'place': 'Место (подробно)', 'online': 'Онлайн', 'sport': 'Вид спорта',
        'levels': 'Уровни', 'format': 'Формат', 'fee': 'Взнос', 'prize': 'Призы', 'deadline': 'Регистрация до',
        'link': 'Ссылка организатора', 'img': 'Картинка', 'descr': 'Описание', 'show': 'Показывать',
        'country': 'Страна', 'll': 'Координаты', 'reg': 'Ссылка на регистрацию', 'res': 'Ссылка на результаты', 'org': 'Организатор',
        'promo': 'Промо', 'tg': 'Telegram', 'rs': 'Регистрация с', 'full': 'Мест нет'}
PROMO_MAX = 3  # сколько турниров можно выделить одновременно (ближайшие по дате)

TR = dict(zip('абвгдеёжзийклмнопрстуфхцчшщъыьэюя',
              ['a', 'b', 'v', 'g', 'd', 'e', 'e', 'zh', 'z', 'i', 'y', 'k', 'l', 'm', 'n', 'o', 'p', 'r', 's', 't', 'u', 'f',
               'h', 'c', 'ch', 'sh', 'sch', '', 'y', '', 'e', 'yu', 'ya']))


# ---------------- данные ----------------
def slug(s):
    s = ''.join(TR.get(ch, ch) for ch in str(s).lower())
    return re.sub(r'[^a-z0-9]+', '-', s).strip('-') or 'x'


def pdate(s):
    s = (s or '').strip()
    m = re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})', s) or None
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.match(r'^(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})', s)
        if not m:
            return None
        d, mo, y = map(int, m.groups())
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def gimg(u, w, h=0):
    """Афиша с Google Диска (lh3.googleusercontent.com/d/ID): Google сам отдаёт уменьшенную копию в WebP —
    =w800-rw (по ширине) или =w96-h96-c-rw (квадрат с обрезкой). Остальные ссылки — как есть."""
    if not re.match(r'^https://lh3\.googleusercontent\.com/d/[\w-]+$', u or ''):
        return u
    return u + ('=w%d-h%d-c-rw' % (w, h) if h else '=w%d-rw' % w)


RAW_CSV = ''
HOME_DROP = ('Описание', 'Telegram', 'Промо', 'Организатор')


def home_csv():
    """Предстоящие турниры для главной, вписываются прямо в страницу: календарь виден сразу,
    без ожидания Google Таблицы. Без описаний (они приходят со свежими данными через 1–2 с)."""
    if not RAW_CSV:
        return ''
    rows = list(csv.reader(io.StringIO(RAW_CSV)))
    if not rows or 'Название' not in rows[0]:
        return ''
    head = [h.strip() for h in rows[0]]
    ci = {h: i for i, h in enumerate(head)}
    drop = {ci[h] for h in HOME_DROP if h in ci}
    keep = [rows[0]]
    for r in rows[1:]:
        g = lambda k: (r[ci[k]] if k in ci and ci[k] < len(r) else '').strip()
        st = pdate(g('Дата начала'))
        en = pdate(g('Дата окончания')) or st
        if st and g('Название') and en and en >= TODAY - dt.timedelta(days=1):
            keep.append(r)
    out = io.StringIO()
    w = csv.writer(out, lineterminator='\n')
    for r in keep:
        w.writerow(['' if i in drop else v for i, v in enumerate(r)])
    return out.getvalue()


def url_ok(u):
    u = (u or '').strip()
    return u if re.match(r'^https?://\S+$', u) else ''


def load_csv(argv):
    if len(argv) > 1 and os.path.exists(argv[1]):
        with open(argv[1], encoding='utf-8-sig') as f:
            return f.read()
    last = None
    for u in CSV_URLS:
        try:
            req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0 polygon-pages'})
            with urllib.request.urlopen(req, timeout=60) as r:
                text = r.read().decode('utf-8-sig')
            if 'Название' in text[:400]:
                return text
        except Exception as e:  # пробуем следующий источник
            last = e
    sys.exit('Не удалось загрузить таблицу: %s' % last)


def promo_on(v, end):
    """Колонка «Промо»: «да» — до конца турнира, «до 31.12» / «31.12.2026» — до этой даты, пусто или «нет» — выключено."""
    v = (v or '').strip().lower()
    if not v or v in ('нет', 'no', '0', '-', '—', '–') or end < TODAY:
        return False
    m = re.search(r'(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?', v)
    if m:
        y = int(m.group(3)) if m.group(3) else TODAY.year
        try:
            until = dt.date(y, int(m.group(2)), int(m.group(1)))
        except ValueError:
            return True
        if not m.group(3) and until < TODAY - dt.timedelta(days=180):
            until = until.replace(year=y + 1)
        return until >= TODAY
    return True


def parse(text):
    rows = list(csv.reader(io.StringIO(text)))
    head = [h.strip() for h in rows[0]]
    idx = {k: (head.index(v) if v in head else -1) for k, v in COLS.items()}
    events, seen = [], set()
    for r in rows[1:]:
        g = lambda k: (r[idx[k]].strip() if idx[k] >= 0 and idx[k] < len(r) else '')
        title, start = g('title'), pdate(g('start'))
        if not title or not start or g('show').lower() in ('нет', 'no', 'false', '0', 'скрыть'):
            continue
        end = pdate(g('end')) or start
        if end < start:
            end = start
        eid = re.sub(r'[^\w-]', '', g('id')) or slug(title + '-' + start.isoformat())
        if eid in seen:
            continue
        seen.add(eid)
        city_raw = g('city') or 'Город уточняется'
        online = g('online').lower() in ('да', 'yes', '1', 'true') or city_raw.lower() == 'онлайн'
        country = g('country')
        abroad = bool(country) and not re.match(r'^(росси|рф$)', country, re.I)
        city = 'Онлайн' if online else city_raw
        city_short = city.split(',')[0].strip()
        sport = g('sport') if g('sport') in SPORTS else ('Кроссфит' if not g('sport') else 'Другое')
        events.append({
            'id': eid, 'title': title, 'start': start, 'end': end, 'qs': pdate(g('qs')), 'qe': pdate(g('qe')),
            'city': city, 'city_short': city_short, 'place': g('place'), 'online': online, 'country': country, 'abroad': abroad, 'll': parse_ll(g('ll')),
            'sport': sport, 'levels': [x.strip() for x in g('levels').split(',') if x.strip()],
            'format': [x.strip() for x in g('format').split(',') if x.strip()],
            'fee': g('fee'), 'prize': g('prize'), 'deadline': pdate(g('deadline')),
            'link': url_ok(g('link')), 'reg': url_ok(g('reg')), 'res': url_ok(g('res')), 'img': url_ok(g('img')), 'descr': g('descr'),
            'org': '' if g('org') in ('—', '-', '–') else g('org'),
            'past': end < TODAY, 'promo': promo_on(g('promo'), end), 'listed': tg_date(g('tg')),
            'reg_from': pdate(g('rs')), 'full': full_state(g('full')),
        })
    events.sort(key=lambda e: (e['start'], e['title']))
    return events


# ---------------- форматирование ----------------
E = lambda s: html.escape(str(s or ''), quote=True)


def fdate(d, year=True):
    return '%d %s%s' % (d.day, MONTHS[d.month - 1], (' %d' % d.year) if year else '')


def frange(a, b):
    if a == b:
        return fdate(a)
    if a.year == b.year and a.month == b.month:
        return '%d–%d %s %d' % (a.day, b.day, MONTHS[a.month - 1], a.year)
    if a.year == b.year:
        return '%s — %s' % (fdate(a, False), fdate(b))
    return '%s — %s' % (fdate(a), fdate(b))


def plural(n, one, few, many):
    n10, n100 = n % 10, n % 100
    return one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many


def status(e):
    if e['past']:
        return 'off', 'Турнир прошёл'
    days = (e['start'] - TODAY).days
    if e['deadline'] and e['deadline'] < TODAY:
        return 'off', 'Регистрация закрыта'
    if e.get('full'):
        return 'off', 'Мест нет' + (' · лист ожидания' if e['full'] == 'wait' else '')
    if e.get('reg_from') and e['reg_from'] > TODAY:
        return 'ok', 'Регистрация с ' + fdate(e['reg_from'], False)
    if e['deadline'] and (e['deadline'] - TODAY).days <= 10:
        return 'hot', 'Регистрация до ' + fdate(e['deadline'], False)
    if days <= 0:
        return 'hot', 'Идёт сейчас'
    if days <= 14:
        return 'hot', 'Старт через %d %s' % (days, plural(days, 'день', 'дня', 'дней'))
    return 'ok', 'Старт ' + fdate(e['start'], False)


def linkify(text):
    out, pos = [], 0
    for m in re.finditer(r'https?://[^\s<>"«»]+', text):
        u = m.group(0).rstrip('.,;:!?)')
        out.append(E(text[pos:m.start()]))
        out.append('<a href="%s" rel="nofollow noopener" target="_blank">%s</a>' % (E(u), E(u if len(u) < 60 else u[:57] + '…')))
        pos = m.start() + len(u)
    out.append(E(text[pos:]))
    return ''.join(out)


def plain(text, n):
    t = re.sub(r'https?://\S+', '', text or '')
    t = re.sub(r'[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D]', '', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t if len(t) <= n else t[:n - 1].rsplit(' ', 1)[0] + '…'


def kind_word(e):
    return {'Кроссфит': 'турнир по кроссфиту', 'Функциональное многоборье': 'турнир по функциональному многоборью',
            'Многоборье ГТО': 'соревнования по многоборью ГТО', 'Фитнес-гонка': 'фитнес-гонка',
            'Тяжёлая атлетика': 'турнир по тяжёлой атлетике'}.get(e['sport'], 'соревнования')


def season():
    """Год для заголовков: с ноября календарь уже в основном про следующий год — пишем сезон «2026–2027»."""
    return '%d–%d' % (TODAY.year, TODAY.year + 1) if TODAY.month >= 11 else str(TODAY.year)


def ev_desc(e, where):
    """Описание турнира для поисковиков: факты из таблицы, затем начало текста организатора — до 160 знаков."""
    k = kind_word(e)
    parts = ['%s: %s, %s' % (k[0].upper() + k[1:], frange(e['start'], e['end']), where)]
    lv = ', '.join(x if i == 0 or x.isupper() or '/' in x else x.lower() for i, x in enumerate(e['levels']))
    fm = ', '.join(e['format']).lower()
    if lv or fm:
        both = ' · '.join(x for x in [lv, fm] if x)
        parts.append(both[0].upper() + both[1:])
    if e['fee'] and len(e['fee']) <= 40:
        parts.append('Взнос ' + e['fee'][0].lower() + e['fee'][1:] if not re.match(r'\d', e['fee']) else 'Взнос ' + e['fee'])
    if e['past']:
        parts.append('Результаты и протокол' if e['res'] else 'Турнир прошёл')
    elif e['deadline']:
        parts.append('Регистрация до ' + fdate(e['deadline']))
    head = '. '.join(parts) + '.'
    rest = 160 - len(head) - 1
    tail = plain(e['descr'], rest) if rest > 40 else ''
    return plain(head + (' ' + tail if tail else ''), 160)


def ev_url(e):
    return '/t/%s/' % e['id']


# ---------------- шаблон ----------------
CSS = r"""
@font-face{font-family:neuesoviet;src:url(/assets/tilda/static.tildacdn.com/tild3037-3862-4139-a463-633065303164/bebas_neue_bold.woff) format('woff');font-weight:100 900;font-style:normal;font-display:swap}
:root{--red:#E20B2D;--ink:#131313;--paper:#fff;--gray:#F5F5F5;--rule:#D9D9D9;--muted:#666;
--display:neuesoviet,'Oswald','Arial Narrow',sans-serif;--serif:'PT Serif',Georgia,serif;--sans:Arial,'Helvetica Neue',sans-serif}
*,*::before,*::after{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.5 var(--sans);-webkit-font-smoothing:antialiased}
a{color:inherit}
.wrap{max-width:1180px;margin:0 auto;padding:0 20px}
.top{border-bottom:3px solid var(--ink)}
.top .wrap{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:72px}
.logo{display:inline-flex;align-items:center;text-decoration:none;color:var(--ink)}
.logo img{display:block;height:44px;width:auto}
.logo small{display:block;margin-left:14px;padding-left:14px;border-left:2px solid var(--ink);font-family:Arial,Helvetica,sans-serif;font-size:12px;font-weight:700;line-height:1.5;letter-spacing:.02em;text-transform:uppercase;white-space:nowrap}
.row.wi{grid-template-columns:56px 84px minmax(0,1fr) auto;gap:8px 16px}
.thumbl{display:block;line-height:0;text-decoration:none}
.row .thumb{display:block;width:56px;height:56px;object-fit:cover;border:1px solid var(--rule);background:var(--gray)}
.row .thumb.none{display:flex;align-items:center;justify-content:center;line-height:1;font-family:var(--display);font-weight:700;color:#fff;background:var(--red);border-color:var(--red);font-size:22px}
.top nav{display:flex;gap:8px;flex-wrap:wrap}
.top{position:relative;z-index:40;background:var(--paper)}.brk{display:none}
.cat>summary{list-style:none;display:inline-flex;align-items:center;gap:8px;min-height:36px;padding:0 12px;font-family:var(--display);font-size:13px;letter-spacing:.08em;text-transform:uppercase;border:1px solid var(--ink);background:var(--paper);color:var(--ink);cursor:pointer;user-select:none;white-space:nowrap}
.cat>summary::-webkit-details-marker{display:none}.cat>summary::after{content:'';width:7px;height:7px;border-right:2px solid currentColor;border-bottom:2px solid currentColor;transform:translateY(-2px) rotate(45deg);transition:transform .15s}
.cat[open]>summary{background:var(--ink);color:#fff}.cat[open]>summary::after{transform:translateY(2px) rotate(-135deg)}
.catm{position:absolute;left:0;right:0;top:100%;margin-top:3px;background:var(--paper);border-bottom:3px solid var(--ink);box-shadow:0 18px 30px rgba(0,0,0,.12)}
.catg{max-width:1180px;margin:0 auto;padding:22px 20px 24px;display:grid;grid-template-columns:1.8fr 1fr 1.3fr 1fr;gap:8px 32px}
.catg b{display:block;font-family:var(--display);font-weight:500;font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:0 0 8px;padding-bottom:6px;border-bottom:1px solid var(--rule)}
.catg a{display:flex;justify-content:space-between;gap:10px;padding:5px 0;text-decoration:none;font-size:15px;line-height:1.3}.catg a:hover{color:var(--red)}
.catg a span{color:var(--muted);font-size:13px}.catg a.all{color:var(--red);font-weight:700;margin-top:4px}.catc{columns:2;column-gap:24px}.catc a{break-inside:avoid}
@media (max-width:760px){.brk{display:block;order:2;flex-basis:100%;height:0}.cat{order:4}.top .srch{flex:1 1 0;min-width:0}.cat>summary{min-height:38px}.catg{grid-template-columns:1fr 1fr;gap:18px 20px;padding:16px 20px 18px}.catc{columns:1}.catm{max-height:calc(100vh - 110px);overflow:auto}.catg a{padding:7px 0}}
.srch{flex:1;max-width:440px;margin:0}
.srch input{width:100%;box-sizing:border-box;height:40px;padding:0 14px 0 38px;border:1px solid var(--ink);border-radius:0;font:inherit;font-size:15px;background:var(--paper) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='18' height='18' fill='none' stroke='%23131313' stroke-width='2'%3E%3Ccircle cx='8' cy='8' r='6'/%3E%3Cpath d='M12.5 12.5 17 17'/%3E%3C/svg%3E") no-repeat 12px center;-webkit-appearance:none;appearance:none}
.srch input:focus{outline:2px solid var(--red);outline-offset:-1px}
.srch.big{max-width:none;margin:8px 0 6px}.srch.big input{height:52px;font-size:18px}
.row.sr{grid-template-columns:minmax(0,1fr) auto}
#res h2{margin-top:28px}
.row.promo{background:#FFF1F3;box-shadow:inset 6px 0 0 var(--red);padding-left:16px;padding-right:12px}
.pbadge{display:inline-block;background:var(--red);color:#fff;font-family:var(--display);font-size:12px;letter-spacing:.1em;text-transform:uppercase;padding:3px 8px}
.row .pbadge{font-size:11px;padding:2px 7px;margin-bottom:6px}
.promo-sec{margin:26px 0 30px}.promo-sec .ph2{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap;border-bottom:3px solid var(--ink);padding-bottom:8px;margin-bottom:18px}.promo-sec h2{margin:0}
.pgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:20px}
.pcard{display:flex;border:2px solid var(--ink);background:var(--paper);min-height:220px}
.pimg{flex:none;width:180px;background:var(--ink);display:flex;align-items:center;justify-content:center;overflow:hidden;text-decoration:none}
.pimg img{width:100%;height:100%;object-fit:cover;display:block}
.pimg .ph{color:#fff;font-family:var(--display);font-weight:700;font-size:22px;line-height:1.05;padding:16px;text-transform:uppercase}
.pbody{padding:16px 18px;display:flex;flex-direction:column;gap:10px;min-width:0;flex:1}.pbody .pbadge{align-self:flex-start}
.pbody a.t{font-family:var(--display);font-weight:500;font-size:24px;line-height:1.05;text-transform:uppercase;text-decoration:none}
.pacts{display:flex;gap:8px;flex-wrap:wrap;margin-top:auto}
@media(max-width:520px){.pgrid{grid-template-columns:1fr}.pcard{flex-direction:column}.pimg{width:100%;height:180px}}
.soon{margin:26px 0 8px;padding:6px 18px 2px;border:2px solid var(--red)}.soon h2{color:var(--red)}.soon .list{margin-bottom:8px}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:0 16px;font-family:var(--display);font-size:15px;letter-spacing:.08em;text-transform:uppercase;text-decoration:none;border:1px solid var(--red);background:var(--red);color:#fff;cursor:pointer}
.btn.ghost{background:var(--paper);border-color:var(--ink);color:var(--ink)}
@media (max-width:1100px){.top nav .btn.lbnew{display:none}}
.btn.sm{min-height:36px;font-size:13px;padding:0 12px}
.resform{margin-top:18px;padding:14px;border:1px dashed var(--ink)}.resform h3{margin:0 0 6px;font-family:var(--display);font-size:16px;letter-spacing:.06em;text-transform:uppercase}.resform p{margin:0 0 10px;font-size:14px}.resform input{width:100%;box-sizing:border-box;min-height:40px;margin:0 0 8px;padding:0 10px;border:1px solid var(--ink);font:inherit;font-size:15px;background:#fff}.resform .hp{position:absolute;left:-5000px;width:1px;height:1px;overflow:hidden}.resform .ok{font-weight:700;color:var(--red)}
.fixform{margin-top:18px;border-top:1px solid var(--rule);padding-top:12px}.fixform summary{cursor:pointer;font-size:14px;color:var(--muted);text-decoration:underline}.fixform form{margin-top:10px}.fixform p{margin:0 0 8px;font-size:14px}.fixform select,.fixform textarea,.fixform input{width:100%;box-sizing:border-box;min-height:40px;margin:0 0 8px;padding:8px 10px;border:1px solid var(--ink);font:inherit;font-size:15px;background:#fff}.fixform .hp{position:absolute;left:-5000px;width:1px;height:1px;overflow:hidden}.fixform .ok{font-weight:700;color:var(--red)}
.crumbs{font-size:13px;color:var(--muted);margin:22px 0 0}
.crumbs a{color:var(--muted)}
.orghead{display:flex;gap:22px;align-items:center;margin-top:18px}.orghead .kicker{margin-top:0}.orglogo{flex:none;width:104px;height:104px;object-fit:cover;border-radius:50%;border:1px solid var(--rule);background:#fff}
.ologo{width:28px;height:28px;object-fit:cover;border-radius:50%;border:1px solid var(--rule);vertical-align:middle;margin-right:10px;background:#fff}.dlogo{width:24px;height:24px;object-fit:cover;border-radius:50%;vertical-align:-6px;margin-right:8px;border:1px solid var(--rule)}
@media (max-width:760px){.orghead{gap:14px}.orglogo{width:64px;height:64px}}
.kicker{font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:var(--red);margin-top:18px}
h1{font-family:var(--display);font-weight:500;font-size:clamp(34px,5vw,60px);line-height:1.02;text-transform:uppercase;margin:8px 0 10px;overflow-wrap:anywhere}
h2{font-family:var(--display);font-weight:500;font-size:30px;text-transform:uppercase;margin:0;border-bottom:3px solid var(--ink);padding-bottom:6px}
.dateline{font-family:var(--serif);font-size:20px;color:#333;display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center}
.st{font-family:var(--display);font-size:13px;letter-spacing:.08em;text-transform:uppercase;padding:4px 10px}
.st.hot{background:var(--red);color:#fff}.st.ok{background:var(--ink);color:#fff}.st.off{border:1px solid var(--rule);color:var(--muted)}
.grid{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:36px;margin:28px 0 48px;border-top:6px solid var(--red);padding-top:22px}
.text{font-family:var(--serif);font-size:18px;line-height:1.65;white-space:pre-line;overflow-wrap:anywhere}
.text a{color:var(--red)}
.poster{width:100%;display:block;margin-bottom:14px;background:var(--gray)}.poster.gen{height:auto;border:1px solid var(--rule)}
.row .thumb.none.s-fm{background:var(--ink);border-color:var(--ink)}.row .thumb.none.s-gto{background:#1f5fae;border-color:#1f5fae;font-size:16px}.row .thumb.none.s-fr{background:#fff;color:var(--red);border-color:var(--red)}.row .thumb.none.s-ta{background:#555;border-color:#555}
dl.facts{margin:0;border-top:3px solid var(--ink)}
dl.facts div{padding:10px 0;border-bottom:1px solid var(--rule)}
dt{font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
dd{margin:2px 0 0;overflow-wrap:anywhere}
.actions{display:flex;flex-direction:column;gap:8px;margin-top:16px}
.note{font-family:var(--serif);font-style:italic;font-size:14px;color:var(--muted)}
.list{margin:0 0 40px;padding:0;list-style:none}
.month{font-family:var(--display);font-weight:500;font-size:48px;line-height:1;text-transform:uppercase;color:var(--red);margin:36px 0 0;border-bottom:1px solid var(--ink);padding-bottom:6px}
.row{display:grid;grid-template-columns:96px minmax(0,1fr) auto;gap:8px 22px;align-items:center;padding:16px 0;border-bottom:1px solid var(--rule)}
.day{font-family:var(--display);font-weight:500;font-size:40px;line-height:1}
.day small{display:block;font-size:12px;letter-spacing:.12em;color:var(--muted);text-transform:uppercase;font-weight:500;margin-top:4px}
.row a.t{font-family:var(--display);font-weight:500;font-size:23px;line-height:1.1;text-transform:uppercase;text-decoration:none;overflow-wrap:anywhere}
.row a.t:hover{color:var(--red)}
.meta{font-family:var(--serif);color:#444;font-size:15px}
.lead{font-family:var(--serif);font-size:19px;color:#333;max-width:780px;margin:0 0 8px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 4px}
.chips a{font-family:var(--display);font-size:14px;letter-spacing:.06em;text-transform:uppercase;text-decoration:none;border:1px solid var(--ink);padding:6px 12px}
.chips a:hover{background:var(--ink);color:#fff}
.chips a span{color:var(--red);margin-left:6px}
.chips button{font-family:var(--display);font-size:14px;letter-spacing:.06em;text-transform:uppercase;border:1px solid var(--ink);padding:6px 12px;background:var(--paper);color:var(--ink);cursor:pointer}
.chips button span{color:var(--red);margin-left:6px}.chips button[aria-pressed=true]{background:var(--ink);color:#fff}.chips button[aria-pressed=true] span{color:#fff}
a.st.res{text-decoration:none;white-space:nowrap}a.st.res:hover{background:var(--red)}
.cityorgs{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;margin-top:12px}
.cityorgs a{display:grid;grid-template-columns:40px 1fr;column-gap:12px;align-items:center;padding:10px 12px;border:1px solid var(--rule);text-decoration:none;color:var(--ink)}
.cityorgs a:hover{border-color:var(--ink)}.cityorgs img,.cityorgs .ol0{grid-row:span 2;width:40px;height:40px;border-radius:50%;object-fit:cover;background:#fff;border:1px solid var(--rule)}
.cityorgs .ol0{display:flex;align-items:center;justify-content:center;font-family:var(--display);font-size:20px;background:var(--ink);color:#fff}
.cityorgs b{font-weight:600;font-size:15px;line-height:1.25}.cityorgs small{color:var(--muted);font-size:13px}
.row[hidden],.list[hidden],.month[hidden]{display:none}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:0;border-top:3px solid var(--ink);border-left:1px solid var(--rule);margin:22px 0 0}
.tiles>div{border-right:1px solid var(--rule);border-bottom:1px solid var(--rule);padding:12px 14px 14px;min-width:0}
.tiles dt{margin-bottom:4px}.tiles .v{font-family:var(--display);font-weight:500;font-size:24px;line-height:1.08;text-transform:uppercase;overflow-wrap:anywhere}
.tiles .v.sm{font-family:var(--serif);font-weight:400;font-size:16px;line-height:1.4;text-transform:none}
.tiles .s{font-family:var(--serif);font-size:14px;color:var(--muted);margin-top:4px;overflow-wrap:anywhere}
.tiles a.route{display:inline-block;margin-top:8px;font-family:var(--display);font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:var(--red);text-decoration:none;border-bottom:1px solid currentColor}
.tiles .t-reg.hot{background:var(--red);color:#fff}.tiles .t-reg.hot dt,.tiles .t-reg.hot .s{color:#fff}
.cd b{font-variant-numeric:tabular-nums}
@media (max-width:760px){.tiles{grid-template-columns:repeat(2,minmax(0,1fr))}.tiles .v{font-size:20px}}
.lblive{margin:32px 0 0;border-top:6px solid var(--red);padding-top:18px}.lblive .lbh{display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px}.lblive h2{margin:0}
.lbon{display:none;align-items:center;gap:8px;background:var(--red);color:#fff;font-family:var(--display);font-size:13px;letter-spacing:.08em;text-transform:uppercase;padding:4px 10px}.lblive.on .lbon{display:inline-flex}
.lbon i{width:8px;height:8px;border-radius:50%;background:#fff;animation:lbp 1.6s ease-in-out infinite}@keyframes lbp{50%{opacity:.35}}@media (prefers-reduced-motion:reduce){.lbon i{animation:none}}
.lblive iframe{display:block;width:100%;height:640px;border:0;margin-top:6px}
.share{margin-top:18px;padding-top:14px;border-top:1px solid var(--rule)}.share h3{margin:0 0 8px;font-family:var(--display);font-weight:500;font-size:16px;letter-spacing:.06em;text-transform:uppercase}.share-row{display:flex;flex-wrap:wrap;gap:6px}
.kpis{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0;border-top:1px solid var(--ink);border-left:1px solid var(--ink);margin:24px 0 8px}.kpis div{border-right:1px solid var(--ink);border-bottom:1px solid var(--ink);padding:14px 16px}.kpis b{display:block;font-family:var(--display);font-size:44px;line-height:1;color:var(--red);font-weight:500}.kpis span{font-size:14px;color:var(--muted)}.bars{margin:12px 0}.bar{display:grid;grid-template-columns:150px minmax(0,1fr) 44px;gap:12px;align-items:center;padding:5px 0;border-bottom:1px solid var(--rule)}.bar .bl{font-size:15px}.bar .bt{height:14px;background:var(--rule,#eee)}.bar .bt i{display:block;height:100%;background:var(--red)}.bar b{font-family:var(--display);font-size:18px;font-weight:500;text-align:right}.facts-list{padding-left:20px}.facts-list li{margin:6px 0}@media (max-width:760px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.kpis b{font-size:34px}.bar{grid-template-columns:110px minmax(0,1fr) 36px}}
section{margin-top:44px}
.foot{margin-top:60px;border-top:3px solid var(--ink);padding:26px 0 40px;font-size:14px;color:var(--muted)}
.foot a{color:var(--ink)}
.cta{background:var(--gray);padding:22px;margin:40px 0 0;display:flex;flex-wrap:wrap;gap:12px 24px;align-items:center;justify-content:space-between}
.cta b{font-family:var(--display);font-size:22px;text-transform:uppercase;font-weight:500}
.tools{display:flex;gap:8px;flex-wrap:wrap;align-items:flex-start;margin-top:4px}.tools>.btn,.tools>.sharebox{flex:1 1 140px}.sharebox summary{list-style:none;cursor:pointer;width:100%;box-sizing:border-box}.sharebox summary::-webkit-details-marker{display:none}.sharebox[open] summary{background:#111;color:#fff}.sharebox .share-row{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}.tools-note{margin:2px 0 4px;font-size:14px}.srclink{font-size:14px;color:var(--muted);margin-top:4px}.btn.follow{display:inline-flex;align-items:center;justify-content:center;gap:8px}.follow-note{margin:-4px 0 8px;font-size:14px}
.lbmk{border:3px solid var(--red);padding:18px 20px;margin:28px 0;display:flex;flex-wrap:wrap;gap:14px 24px;align-items:center;justify-content:space-between}
.lbmk>div:first-child{flex:1 1 360px}.lbmk b{display:block;font-family:var(--display);font-size:22px;text-transform:uppercase;font-weight:500;margin-bottom:4px}
.lbmk span{display:block;font-size:15px;line-height:1.5}.lbmk-b{display:flex;flex-wrap:wrap;gap:8px}
@media (max-width:760px){.grid{grid-template-columns:1fr}.row{grid-template-columns:64px minmax(0,1fr)}.row .st{grid-column:2;justify-self:start}.day{font-size:30px}.top nav .btn.ghost{display:none}.logo img{height:34px}.logo small{font-size:10px;margin-left:10px;padding-left:10px}.top .wrap{flex-wrap:wrap;padding-top:10px;padding-bottom:10px}.srch{order:3;flex-basis:100%;max-width:none}.top .srch input{height:38px}.row.wi{grid-template-columns:44px 56px minmax(0,1fr)}.row.wi .st{grid-column:3}.row .thumb{width:44px;height:44px}}
"""

FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Oswald:wght@500;600;700&family=PT+Serif:ital,wght@0,400;0,700;1,400&display=swap">')


MENU = ['']  # выпадающее меню «Каталог» в шапке; собирается в build()
MENU_JS = ('<script>(function(){var d=document.querySelector(".cat");if(!d)return;var t;'
           'var hov=window.matchMedia&&matchMedia("(hover:hover) and (pointer:fine)").matches;'
           'if(hov){d.addEventListener("mouseenter",function(){clearTimeout(t);d.open=true});'
           'd.addEventListener("mouseleave",function(){t=setTimeout(function(){d.open=false},250)})}'
           'document.addEventListener("click",function(e){if(d.open&&!d.contains(e.target))d.open=false});'
           'document.addEventListener("keydown",function(e){if(e.key==="Escape")d.open=false})})()</script>')



# версия стилей в адресе: после правки CSS браузеры берут новый файл, а не дневную копию из кэша
CSS_V = hashlib.md5(CSS.encode('utf-8')).hexdigest()[:8]

def catalog_menu(events, city_pages, by_city):
    """Каталог в шапке: города (по числу предстоящих), уровни, виды спорта, разделы."""
    up = [e for e in events if not e['past'] and not e['abroad']]
    a = lambda h, t, n=None: '<a href="%s">%s%s</a>' % (h, E(t), '<span>%d</span>' % n if n else '')
    cities = sorted(((c, sum(1 for e in by_city[c] if not e['past'])) for c in city_pages.values()), key=lambda x: (-x[1], x[0]))
    top = [x for x in cities if x[1]][:10]
    col1 = ''.join(a('/goroda/%s/' % slug(c), c, n) for c, n in top) + a('/goroda/', 'Все города →').replace('<a ', '<a class="all" ', 1)
    lv_n = [('/uroven/%s/' % s, {'Дети и подростки': 'Дети'}.get(lv, lv), sum(1 for e in up if lv in e['levels'])) for lv, (s, h, _) in LEVELS.items()]
    sp_n = [('/vid/%s/' % s, h, sum(1 for e in up if e['sport'] == sp)) for sp, (s, h, _) in SPORTS.items()] + \
        [('/za-rubezhom/', 'За рубежом', sum(1 for e in events if e['abroad'] and not e['past']))]
    col2 = ''.join(a(*x) for x in lv_n if x[2])  # пустые разделы в меню не показываем
    col3 = ''.join(a(*x) for x in sp_n if x[2])
    iy = TODAY.year if TODAY.month >= 11 else TODAY.year - 1
    col4 = (a('/', 'Все предстоящие') + a('/rezultaty/', 'Результаты') + a('/arhiv/', 'Архив') + a('/org/', 'Организаторы') +
            a('/itogi-%d/' % iy, 'Итоги %d года' % iy) + a(MAIN, 'Календарь с картой') +
            a('/lb/?new=1', 'Создать лидерборд') + a('/lb/?q=', 'Найти атлета'))
    return ('<details class="cat"><summary data-goal="catalog_menu">Каталог</summary><div class="catm"><div class="catg" role="navigation" aria-label="Каталог турниров">'
            '<div><b>Города</b><div class="catc">%s</div></div><div><b>Уровень</b>%s</div><div><b>Вид спорта</b>%s</div><div><b>Разделы</b>%s</div>'
            '</div></div></details>') % (col1, col2, col3, col4)


def cities_index(events, city_pages, by_city):
    rows = [(c, sum(1 for e in by_city[c] if not e['past']), len(by_city[c])) for c in city_pages.values()]
    chip = lambda c, n: '<a href="/goroda/%s/">%s<span>%d</span></a>' % (slug(c), E(c), n)
    act = sorted([r for r in rows if r[1]], key=lambda r: (-r[1], r[0]))
    arc = sorted([r for r in rows if not r[1]], key=lambda r: r[0])
    body = ('<div class="crumbs"><a href="/">Все турниры</a></div><h1>Города</h1>'
            '<p class="lead">Соревнования по кроссфиту, функциональному многоборью и ГТО в %d %s России. '
            'Выберите город — там все турниры с датами, уровнями и ссылками на регистрацию.</p>'
            '<h2 style="margin-top:28px">Есть предстоящие турниры</h2><div class="chips">%s</div>'
            '%s') % (len(rows), plural(len(rows), 'городе', 'городах', 'городах'), ''.join(chip(c, n) for c, n, _ in act),
                     ('<h2 style="margin-top:28px">Турниры уже прошли</h2><p class="note">Число — сколько турниров было в архиве «Полигона».</p><div class="chips">%s</div>' % ''.join(chip(c, t) for c, _, t in arc)) if arc else '')
    write('/goroda/', page('/goroda/', 'Соревнования по кроссфиту и функциональному многоборью по городам России | ' + BRAND,
                           'Турниры по кроссфиту, функциональному многоборью и ГТО в городах России: Москва, Санкт-Петербург, Новосибирск, Екатеринбург и другие.', body))


def page(path, title, desc, body, image='', jsonld=None, noindex=False):
    noindex = noindex or NOINDEX
    canon = SITE + path
    ld = ''.join('<script type="application/ld+json">%s</script>' % json.dumps(x, ensure_ascii=False) for x in (jsonld or []))
    out = ('<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            + VERIFY_META +
            '<title>%s</title><meta name="description" content="%s"><link rel="canonical" href="%s">%s'
            '<meta property="og:type" content="website"><meta property="og:site_name" content="%s"><meta property="og:title" content="%s">'
            '<meta property="og:description" content="%s"><meta property="og:url" content="%s">%s'
            '<link rel="icon" href="%sfavicon.ico">%s<link rel="stylesheet" href="/assets/style.css?v=%s">%s</head><body>'
            '<header class="top"><div class="wrap"><a class="logo" data-goal="calendar_open" href="%s" title="Календарь соревнований «Полигон»"><img src="%s" alt="Полигон" height="44">'
            '<small>Встретимся<br>на соревнованиях!</small></a>'
            '<i class="brk"></i><form class="srch" action="/poisk/" role="search"><input type="search" name="q" placeholder="Поиск: турнир или город" aria-label="Поиск турнира или города"></form>'
            '%s<nav><a class="btn sm ghost lbnew" data-goal="lb_new" href="/lb/?new=1">Создать лидерборд</a><a class="btn sm" href="%sorganizers">Разместить турнир</a></nav></div></header>'
            '<main class="wrap">%s</main>'
            '<footer class="wrap foot">«Полигон» — бесплатная площадка с анонсами соревнований по кроссфиту, функциональному многоборью и ГТО в России и СНГ. '
            '<a href="%s">Интерактивный календарь</a> · <a href="%s">Telegram-канал</a> · <a href="/rezultaty/">Результаты</a> · <a href="/arhiv/">Архив</a> · <a href="/org/">Организаторы</a> · '
            '<a href="%sorganizers">Разместить турнир бесплатно</a></footer>' + METRIKA_JS + MENU_JS + '</body></html>') % (
        E(title), E(desc), E(canon), '<meta name="robots" content="noindex">' if noindex else '',
        BRAND, E(title), E(desc), E(canon), (('<meta property="og:image" content="%s"><meta name="twitter:card" content="summary_large_image">' % E(image)) + ('<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">' if '/og/' in image else '')) if image else '',
        MAIN, FONTS, CSS_V, ld, MAIN, LOGO_SVG, MENU[0], MAIN, body, MAIN, TG, MAIN)
    # без Тильды корень сайта — главная с календарём, а «Все турниры» живут на /turniry/
    return out.replace('href="/"', 'href="%s"' % CAT) if ROOT else out


# баннер «Полигон | Встретимся на соревнованиях!» — тот же логотип, что в шапке thepolygon.ru (Tilda); ведёт на календарь
LOGO_SVG = 'https://static.tildacdn.com/tild6433-3766-4264-b461-663931616135/photo.svg'


BASE = urlparse(SITE).path.rstrip('/')  # для адреса вида user.github.io/polygon-pages


def write(path, content):
    if BASE and path.endswith(('/', '.html')):
        content = re.sub(r'(href|src)="/(?!/)(?!%s/)' % re.escape(BASE.strip('/')), r'\1="%s/' % BASE, content)
    full = os.path.join(OUT, path.strip('/'), 'index.html') if path.endswith('/') else os.path.join(OUT, path.strip('/'))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, 'w', encoding='utf-8') as f:
        f.write(content)


# ---------------- страницы из снимка Тильды (режим ROOT) ----------------
# Форма «Разместить турнир»: вместо серверов Тильды заявка уходит в Apps Script (doPost, action=submit),
# афиша — в том же запросе (base64). Проверку полей и окно «Спасибо» делает сам скрипт форм Тильды.
FORMS_JS = r"""(function(){var EXEC=%s;
function el(x){return x&&x.jquery?x[0]:(typeof x==='string'?document.querySelector(x):x)}
function readFile(inp){return new Promise(function(res){var f=inp&&inp.files&&inp.files[0];if(!f)return res(null);
if(f.size>8e6){alert('Файл больше 8 МБ — выберите картинку поменьше');return res(null)}
var r=new FileReader();r.onload=function(){res({name:f.name,type:f.type,data:String(r.result).split(',')[1]})};r.onerror=function(){res(null)};r.readAsDataURL(f)})}
function hook(){if(!(window.tildaForm&&window.tildaForm.send))return setTimeout(hook,200);
window.tildaForm.send=function(formNode,btnNode){var form=el(formNode),btn=el(btnNode),data={};
[].forEach.call(form.elements,function(x){if(!x.name||x.type==='file'||/^(formservices|tildaspec|form-spec)/.test(x.name))return;
if((x.type==='checkbox'||x.type==='radio')&&!x.checked)return;var v=(x.value||'').trim();if(!v)return;data[x.name]=data[x.name]?data[x.name]+'; '+v:v});
if(btn)btn.classList.add('t-btn_sending');
readFile(form.querySelector('.pg-file-input')).then(function(file){
return fetch(EXEC,{method:'POST',mode:'no-cors',body:JSON.stringify({action:'submit',form:(form.querySelector('[name="tildaspec-formname"]')||{}).value||form.id,page:location.href,data:data,file:file})})})
.then(function(){if(btn)btn.classList.remove('t-btn_sending');
try{if(window.ym)ym(%s,'reachGoal','event_submit')}catch(e){}
window.tildaForm.successEnd(form,form.getAttribute('data-success-url')||'',form.getAttribute('data-success-callback')||'')})
.catch(function(){if(btn)btn.classList.remove('t-btn_sending');alert('Не получилось отправить заявку. Попробуйте ещё раз или напишите нам в Telegram: t.me/polygoncalendarbot')});
return false}}
hook()})();
"""


def tilda_map():
    try:
        with open(os.path.join(TILDA_DIR, 'manifest.json'), encoding='utf-8') as f:
            return json.load(f).get('map') or {}
    except Exception:
        return {}


NO_MAIL = (
    ('на адрес электронной почты Оператора info@thepolygon.ru', 'по телефону Оператора +7 (902) 879-54-55'),
    ('посредством электронной почты на электронный адрес Оператора info@thepolygon.ru', 'по телефону Оператора +7 (902) 879-54-55'),
    ('с помощью электронной почты info@thepolygon.ru', 'по телефону +7 (902) 879-54-55'),
)


LB_NEW = '/lb/?new=1'


def home_title_link(h):
    """Календарь на главной: название турнира ведёт на его страницу /t/… (раскрыть карточку — «Подробнее →»)."""
    old = ("'<h4 class=\"pg-title\"><button type=\"button\" data-toggle=\"' + esc(e.id) + '\" aria-expanded=\"' + open + '\">' + esc(e.title) + '</button></h4>")
    new = ("'<h4 class=\"pg-title\">' + (e.pid ? '<a href=\"' + PAGES + '/t/' + encodeURIComponent(e.pid) + '/\">' + esc(e.title) + '</a>' : "
           "'<button type=\"button\" data-toggle=\"' + esc(e.id) + '\" aria-expanded=\"' + open + '\">' + esc(e.title) + '</button>') + '</h4>")
    if old not in h:
        print('home_title_link: разметка названия в календаре не найдена — ссылка не добавлена')
        return h
    h = h.replace(old, new, 1)
    return h.replace('</head>', '<style>.pg-title a{color:inherit;text-decoration:none}.pg-title a:hover{color:#e30b2f}</style></head>', 1)


def tilda_lb_button(h):
    """Кнопка «Создать лидерборд» в шапке Тильды: копия кнопки «Каталог турниров» (на экранах от 1200 px),
    пункты меню сдвигаются левее, чтобы освободить место; в мобильном меню — отдельный пункт."""
    SHIFT, W = 110, 170
    for m in list(re.finditer(r"<div class='t396__elem tn-elem tn-elem__(\d+)' data-elem-id='(\d+)'[^>]*>\s*<a class='tn-atom'\s*href=\"#submenu:catalog\".*?</div> (?=<div class='t396__elem|</div>)", h, re.S)):
        cls, eid = m.groups()
        rec = cls[:-len(eid)]
        new = eid[:-1] + '9'
        if "data-elem-id='%s'" % new in h:
            continue
        # сдвинуть пункты меню этой шапки влево (только основная раскладка, от 1200 px)
        ids = re.findall(r"<div class='t396__elem tn-elem tn-elem__%s(\d+)' data-elem-id='\1'[^>]*>\s*<a class='tn-atom'\s*href=\"#(?:calendar|poligon|contacts|submenu:catalog)\"" % rec, h)
        cat_left = None
        for i in ids:
            def mv(x):
                return '%sleft:calc(50%% - 600px + %dpx)' % (x.group(1), int(x.group(2)) - SHIFT)
            h, n = re.subn(r'(#rec%s \.tn-elem\[data-elem-id="%s"\]\{[^}]*?)left:calc\(50%% - 600px \+ (-?\d+)px\)' % (rec, i), mv, h, count=1)
            h = re.sub(r"(data-elem-id='%s'[^>]*?data-field-left-value=\")(-?\d+)" % i, lambda x: x.group(1) + str(int(x.group(2)) - SHIFT), h, count=1)
        b = re.search(r'#rec%s \.tn-elem\[data-elem-id="%s"\]\{[^}]*?left:calc\(50%% - 600px \+ (-?\d+)px\);width:(\d+)px' % (rec, eid), h)
        if not b:
            continue
        left = int(b.group(1)) + int(b.group(2)) + 10
        # стили: каждое правило каталога повторяем для новой кнопки
        def dup(x):
            r = x.group(0).replace('[data-elem-id="%s"]' % eid, '[data-elem-id="%s"]' % new)
            if 'left:calc(50% - 600px' in r:
                r = re.sub(r'left:calc\(50% - 600px \+ -?\d+px\);width:\d+px', 'left:calc(50%% - 600px + %dpx);width:%dpx' % (left, W), r)
            elif re.search(r'\{display:block;top:', r):
                r = re.sub(r'top:-?\d+px', 'top:-200px', r, count=1)
            return x.group(0) + r
        h = re.sub(r'#rec%s \.tn-elem\[data-elem-id="%s"\][^{]*\{[^}]*\}' % (rec, eid), dup, h)
        m2 = re.search(r"<div class='t396__elem tn-elem tn-elem__%s' data-elem-id='%s'.*?</div> (?=<div class='t396__elem|</div>)" % (cls, eid), h, re.S)
        if not m2:
            continue
        el = m2.group(0).replace("tn-elem__%s'" % cls, "tn-elem__%s%s'" % (rec, new)).replace("data-elem-id='%s'" % eid, "data-elem-id='%s'" % new)
        el = el.replace('href="#submenu:catalog"', 'href="/pro/" data-goal="org_menu"').replace('Каталог турниров', 'Организаторам')
        el = re.sub(r'data-field-left-value="-?\d+"', 'data-field-left-value="%d"' % left, el)
        el = re.sub(r'data-field-width-value="\d+"', 'data-field-width-value="%d"' % W, el)
        el = re.sub(r'(data-field-top-res-\d+-value=")-?\d+', r'\g<1>-200', el)
        h = h.replace(m2.group(0), m2.group(0) + el, 1)
    # мобильное меню: «Что такое Полигон?», «Каталог турниров», «Контакты», затем группа «Организаторам»
    # (как это работает, создать лидерборд, разместить мероприятие); отдельная красная кнопка внизу меню скрыта
    if 'pg-mgrp' not in h:
        li = lambda txt: re.search(r'<li class="t450__list_item">\s*<a class="t-menu__link-item "[^>]*>\s*' + txt + r'\s*</a>\s*</li>', h)
        kont, kat = li('Контакты'), li('Каталог турниров')
        if kont and kat and kont.start() < kat.start():
            grp = ('<li class="t450__list_item pg-mgrp"><span class="pg-mh">Организаторам</span><ul class="pg-msub" role="list">'
                   '<li><a class="t-menu__link-item" href="/pro/" data-goal="org_menu">Как это работает</a></li>'
                   '<li><a class="t-menu__link-item" href="%s" data-goal="lb_new">Создать лидерборд</a></li>'
                   '<li><a class="t-menu__link-item" href="#popup:myform">Разместить мероприятие</a></li></ul></li>') % LB_NEW
            seg = kat.group(0) + ' ' + kont.group(0) + ' ' + grp
            h = h[:kont.start()] + seg + h[kat.end():]
            css = ('<style>.t450 .t450__right_buttons{display:none}.pg-mgrp{margin-top:22px}'
                   '.pg-mh{display:block;font:700 18px/1.35 Arial,sans-serif;text-transform:uppercase;color:#131313;margin-bottom:6px}'
                   '.pg-msub{list-style:none;margin:0;padding:0 0 0 14px;border-left:3px solid #e20b2d}.pg-msub li{padding:5px 0}'
                   '.t450 .pg-msub a.t-menu__link-item{font-size:16px !important;text-transform:none !important;font-weight:400 !important}</style>')
            h = h.replace('</head>', css + '</head>', 1)
    return h


def tilda_webp():
    """Тяжёлые PNG/JPG из снимка Тильды → WebP рядом (имя.png.webp), не шире 1280 px.
    Возвращает {старый путь: новый} — только там, где WebP заметно меньше."""
    out = {}
    root = os.path.join(OUT, 'assets', 'tilda')
    if Image is None or not os.path.isdir(root):
        return out
    for d, _, files in os.walk(root):
        for fn in files:
            if not re.search(r'\.(png|jpe?g)$', fn, re.I):
                continue
            f = os.path.join(d, fn)
            size = os.path.getsize(f)
            if size < 40000:
                continue
            try:
                im = Image.open(f)
                im = im.convert('RGBA' if ('A' in im.mode or 'transparency' in im.info) else 'RGB')
                if max(im.size) > 1280:
                    k = 1280 / max(im.size)
                    im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
                im.save(f + '.webp', 'WEBP', quality=80, method=6)
            except Exception as ex:
                print('WebP не получился:', fn, ex)
                continue
            if os.path.getsize(f + '.webp') < size * 0.8:
                rel = '/assets/tilda/' + os.path.relpath(f, root).replace(os.sep, '/')
                out[rel] = rel + '.webp'
            else:
                os.remove(f + '.webp')
    return out


def tilda_speed(h, webp):
    """Ускорение страниц из снимка Тильды: WebP вместо тяжёлых картинок, без повторных подключений стилей и скриптов,
    шрифт заголовков загружается заранее, шрифты Google не задерживают отрисовку."""
    for a, b in webp.items():
        h = h.replace(a, b)
    seen = set()

    def once(m):
        k = m.group(1)
        if k in seen:
            return ''
        seen.add(k)
        return m.group(0)
    h = re.sub(r'<link rel="stylesheet" href="(/assets/tilda/[^"]+)"[^>]*>', once, h)
    h = re.sub(r'<script src="(/assets/tilda/[^"]+)"[^>]*></script>', once, h)
    # шрифты Google: не блокируют показ страницы (текст сразу виден системным шрифтом)
    h = re.sub(r'<link rel="stylesheet" href="(https://fonts\.googleapis\.com/[^"]+)"[^>]*>',
               r'<link rel="preload" as="style" href="\1"><link rel="stylesheet" href="\1" media="print" onload="this.media=\'all\'"><noscript><link rel="stylesheet" href="\1"></noscript>', h)
    # шрифт заголовков подключается из стилей блока — браузер узнаёт о нём поздно; просим заранее
    fp = '/assets/tilda/static.tildacdn.com/tild3037-3862-4139-a463-633065303164/bebas_neue_bold.woff'
    if 'tilda-blocks-page' in h and os.path.exists(os.path.join(OUT, fp.strip('/'))) and 'rel="preload" as="font"' not in h:
        h = h.replace('</title>', '</title><link rel="preload" as="font" type="font/woff" href="%s" crossorigin>' % fp, 1)
    return h


def tilda_pages():
    """Кладёт в сайт страницы и файлы из снимка Тильды. Возвращает True, если снимок есть и включён ROOT."""
    src = os.path.join(TILDA_DIR, 'pages')
    if not (ROOT and os.path.isdir(src)):
        return False
    if os.path.isdir(os.path.join(TILDA_DIR, 'assets')):
        shutil.copytree(os.path.join(TILDA_DIR, 'assets'), os.path.join(OUT, 'assets', 'tilda'), dirs_exist_ok=True)
    webp = tilda_webp()
    if os.path.exists(os.path.join(TILDA_DIR, 'favicon.ico')):
        shutil.copy(os.path.join(TILDA_DIR, 'favicon.ico'), os.path.join(OUT, 'favicon.ico'))
    write('/assets/forms.js', FORMS_JS % (json.dumps(EXEC_URL), METRIKA_ID or '0'))
    if os.path.isdir('lb'):  # лидерборды: статическая страница, данные берёт из Apps Script
        shutil.copytree('lb', os.path.join(OUT, 'lb'), dirs_exist_ok=True)
    if os.path.isdir('pro'):  # /pro/ — страница «Организаторам» (/org/ — уже список организаторов)
        shutil.copytree('pro', os.path.join(OUT, 'pro'), dirs_exist_ok=True)
    for name, path in (('index.html', '/'), ('organizers.html', '/organizers.html'), ('privacy.html', '/privacy.html'), ('404.html', '/404.html')):
        f = os.path.join(src, name)
        if not os.path.exists(f):
            continue
        h = open(f, encoding='utf-8').read()
        # из подвала убираем почту info@thepolygon.ru (не настроена; в политике вместо неё телефон)
        # и ссылку «сайт сделали в punks»
        h = re.sub(r"<div class='tn-atom'><a[^>]*(?:mailto:info@thepolygon\.ru|punksdesign\.ru)[^>]*>[^<]*</a></div>",
                   "<div class='tn-atom'></div>", h)
        for a, b in NO_MAIL:
            h = h.replace(a, b)
        h = tilda_lb_button(h)
        h = tilda_speed(h, webp)
        if name == 'index.html':
            h = home_title_link(h)
        hc = home_csv() if name == 'index.html' else ''
        if hc:  # предстоящие турниры прямо в странице — календарь показывается без ожидания таблицы
            h = h.replace('</head>', '<script>window.PG_CSV=%s;</script></head>' % json.dumps(hc, ensure_ascii=False).replace('</', '<\\/'), 1)
        if name == 'index.html' and LBMAP:  # лидерборды и запись через них — для кнопок во всплывающей карточке турнира
            h = h.replace('</head>', '<script>window.PG_LB=%s;</script></head>' % json.dumps(LBMAP, ensure_ascii=False).replace('</', '<\\/'), 1)
        # ссылки на каталог и страницы турниров — на этот же домен
        # (одним проходом: SITE тестовой копии сам содержит turniry.thepolygon.ru)
        h = re.sub(r'https?://(turniry\.)?thepolygon\.ru(/(?=["\'#?]))?',
                   lambda m: SITE + (CAT if m.group(1) and m.group(2) else (m.group(2) or '')), h)
        # файлы Тильды упоминаются и вне href/src (data-original, url(...) в стилях и скриптах)
        h = re.sub(r'(?<![\w/.-])/assets/tilda/', BASE + '/assets/tilda/', h)
        if NOINDEX:
            h = re.sub(r'<meta name="robots"[^>]*>', '', h)
            h = h.replace('<head>', '<head><meta name="robots" content="noindex, nofollow">', 1)
        write(path, h)
    return True


if ROOT:  # логотип в шапке — локальная копия из снимка
    LOGO_SVG = tilda_map().get(LOGO_SVG, LOGO_SVG)


# ---------------- картинки для превью (og:image) ----------------
# Карточка 1200×630 рисуется, если у турнира нет афиши. Нужен Pillow; без него превью просто не будет.
try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    Image = None
FONT_FILES = [os.environ.get('POLYGON_FONT') or '', 'fonts/Oswald.ttf',
              '/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf',
              '/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf']
_FONTS = {}


def _font(size, weight=600):
    key = (size, weight)
    if key not in _FONTS:
        f = None
        for path in FONT_FILES:
            if path and os.path.exists(path):
                try:
                    f = ImageFont.truetype(path, size)
                except OSError:  # файл шрифта скачался битым (вместо шрифта пришла страница) — берём следующий
                    f = None
                    continue
                try:
                    f.set_variation_by_axes([weight])  # Oswald — вариативный шрифт
                except Exception:
                    pass
                break
        _FONTS[key] = f or ImageFont.load_default()
    return _FONTS[key]


def _rub(text, font):
    """В Oswald может не быть знака ₽ — тогда пишем «руб.», чтобы не было пустого квадратика."""
    if '₽' not in text:
        return text
    try:
        ok = font.getmask('₽').getbbox() != font.getmask('\U0010FFFD').getbbox()
    except Exception:
        ok = True
    return text if ok else re.sub(r'\s*₽', ' руб.', text)


def _wrap(draw, text, font, width):
    words, lines, cur = text.split(), [], ''
    for w in words:
        t = (cur + ' ' + w).strip()
        if draw.textlength(t, font=font) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def og_card(path, kicker, title, band, sub=''):
    """Рисует PNG по адресу path (например /og/123.png) и возвращает его полный URL."""
    if Image is None:
        return ''
    W, H, PAD, BAND = 1200, 630, 72, 132
    red, ink, muted = (226, 11, 45), (19, 19, 19), (102, 102, 102)
    img = Image.new('RGB', (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 18, H - BAND], fill=red)
    d.text((PAD, 46), 'ПОЛИГОН', font=_font(44, 700), fill=ink)
    host = urlparse(SITE).netloc
    d.text((W - PAD, 58), host, font=_font(26, 400), fill=muted, anchor='ra')
    y = 132
    if kicker:
        d.text((PAD, y), kicker.upper(), font=_font(34, 500), fill=red)
        y += 58
    title = title.upper()
    room = H - BAND - y - (52 if sub else 24)
    for size in (96, 84, 74, 64, 56, 50):
        f = _font(size, 600)
        lines = _wrap(d, title, f, W - 2 * PAD)
        lh = int(size * 1.08)
        if len(lines) * lh <= room:
            break
    max_lines = max(1, room // lh)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and d.textlength(lines[-1] + '…', font=f) > W - 2 * PAD:
            lines[-1] = lines[-1][:-1]
        lines[-1] = lines[-1].rstrip() + '…'
    for ln in lines:
        d.text((PAD, y), ln, font=f, fill=ink)
        y += lh
    if sub:
        d.text((PAD, y + 8), sub, font=_font(30, 400), fill=muted)
    d.rectangle([0, H - BAND, W, H], fill=red)
    bf = _font(52, 600)
    while d.textlength(band.upper(), font=bf) > W - 2 * PAD and bf.size > 30:
        bf = _font(bf.size - 4, 600)
    d.text((PAD, H - BAND // 2), band.upper(), font=bf, fill=(255, 255, 255), anchor='lm')
    full = os.path.join(OUT, path.strip('/'))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    img.quantize(colors=64, method=Image.Quantize.MEDIANCUT).save(full, optimize=True)
    return SITE + path


def event_og(e):
    if e['img']:
        return e['img']
    where = 'Онлайн' if e['online'] else e['city']
    return og_card('/og/%s.png' % e['id'], e['sport'] or 'Соревнования', e['title'],
                   ' · '.join(x for x in [frange(e['start'], e['end']), where] if x),
                   ', '.join(e['levels']))


# ---------------- разметка schema.org для расширенных сниппетов ----------------
COUNTRY_ISO = {'россия': 'RU', 'рф': 'RU', 'казахстан': 'KZ', 'беларусь': 'BY', 'белоруссия': 'BY', 'оаэ': 'AE', 'объединённые арабские эмираты': 'AE',
               'турция': 'TR', 'израиль': 'IL', 'египет': 'EG', 'таиланд': 'TH', 'тайланд': 'TH', 'грузия': 'GE', 'армения': 'AM', 'азербайджан': 'AZ',
               'узбекистан': 'UZ', 'кыргызстан': 'KG', 'киргизия': 'KG', 'таджикистан': 'TJ', 'сербия': 'RS', 'черногория': 'ME', 'кипр': 'CY',
               'индонезия': 'ID', 'вьетнам': 'VN', 'монголия': 'MN', 'китай': 'CN', 'катар': 'QA', 'саудовская аравия': 'SA', 'бахрейн': 'BH',
               'оман': 'OM', 'мальдивы': 'MV', 'шри-ланка': 'LK', 'индия': 'IN', 'малайзия': 'MY', 'сингапур': 'SG', 'филиппины': 'PH'}


# Нужна ли россиянам виза (для карточки зарубежного турнира). Проверено в декабре 2026 — правила меняются.
VISA = {
    'турция': 'не нужна', 'израиль': 'не нужна', 'казахстан': 'не нужна', 'таиланд': 'не нужна',
    'сербия': 'не нужна', 'китай': 'не нужна (до 30 дней)', 'корея': 'не нужна', 'южная корея': 'не нужна',
    'оаэ': 'не нужна', 'грузия': 'не нужна', 'армения': 'не нужна', 'узбекистан': 'не нужна', 'марокко': 'не нужна',
    'беларусь': 'не нужна', 'таджикистан': 'не нужна', 'кыргызстан': 'не нужна', 'азербайджан': 'не нужна',
    'малайзия': 'не нужна (до 30 дней)', 'катар': 'не нужна', 'саудовская аравия': 'не нужна', 'оман': 'не нужна',
    'иордания': 'не нужна', 'босния и герцеговина': 'не нужна (до 30 дней)', 'вьетнам': 'не нужна',
    'египет': 'ставят по прилёте (около 30 $)', 'индонезия': 'по прилёте или электронная',
    'бахрейн': 'по прилёте или электронная', 'индия': 'электронная',
    'кипр': 'нужна', 'албания': 'нужна', 'черногория': 'нужна',
}


def visa_note(e):
    if not e['abroad'] or e['online']:
        return ''
    c = (e['country'] or e['city'].split(',')[-1]).strip().lower().replace('ё', 'е')
    v = VISA.get(c)
    return (v + ' — проверьте перед поездкой') if v else ''


def country_iso(c):
    c = (c or '').strip()
    if not c:
        return 'RU'
    if re.fullmatch(r'[A-Za-z]{2}', c):
        return c.upper()
    return COUNTRY_ISO.get(c.lower().replace('ё', 'е').replace('объединенные', 'объединённые'), '')


CUR_RE = [('RUB', r'₽|руб|р\.'), ('USD', r'\$|usd|доллар'), ('EUR', r'€|eur|евро'), ('KZT', r'₸|тенге|kzt'),
          ('AED', r'aed|дирхам'), ('TRY', r'try|лир'), ('THB', r'thb|бат'), ('BYN', r'byn|бел\.? ?руб'),
          ('MYR', r'myr|ринггит'), ('ILS', r'ils|₪|шекел'), ('GEL', r'gel|₾|лари'), ('AMD', r'amd|֏|драм'),
          ('UZS', r'uzs|\bсум\b'), ('QAR', r'qar'), ('SAR', r'sar\b'), ('CNY', r'cny|юан'), ('RSD', r'rsd|динар')]
CUR_BIG = ('RUB', 'KZT', 'AMD', 'UZS')  # у этих валют взнос меньше 100 — скорее не цена


def full_state(v):
    """Колонка «Мест нет»: '' — места есть, 'full' — набор закрыт, 'wait' — мест нет, но есть лист ожидания."""
    v = (v or '').strip().lower()
    if not v or v in ('нет', '-', '—', '0'):
        return ''
    return 'wait' if 'ожидан' in v else 'full'


def tg_date(t):
    """Дата публикации турнира на «Полигоне» из колонки Telegram («в дайджесте 23.12.2026 12:06») — для offers.validFrom."""
    m = re.search(r'(\d{1,2})\.(\d{1,2})\.(20\d\d)', t or '')
    try:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None
    except ValueError:
        return None


def fee_offer(fee, country):
    """Минимальный взнос и валюта из свободного текста «Взнос» — для поля offers.price."""
    t = (fee or '').lower()
    if not t:
        return None
    if re.search(r'бесплатн', t) and not re.search(r'\d', t):
        return {'price': '0', 'priceCurrency': 'RUB'}
    cur = next((c for c, rx in CUR_RE if re.search(rx, t)), '')
    if cur == 'RUB' and re.search(r'бел\.? ?руб|byn', t):
        cur = 'BYN'
    if not cur and country_iso(country) == 'RU':
        cur = 'RUB'
    nums = []
    for m in re.finditer(r'\d[\d\s\u00a0\u202f]*\d|\d', t):
        n = int(re.sub(r'\D', '', m.group(0)))
        if (100 if cur in CUR_BIG else 1) <= n <= 1000000 and not 2020 <= n <= 2035:
            nums.append(n)
    if not cur or not nums:
        return None
    return {'price': str(min(nums)), 'priceCurrency': cur}


# ---------------- страницы ----------------
def res_link(e):
    """Ссылка на результаты прошедшего турнира: протокол из таблицы или лидерборд Полигона."""
    if e.get('res'):
        return e['res']
    lb = lb_for(e) if e.get('past') else ''
    return ('https://thepolygon.ru/lb/?%s' % lb) if lb else ''


def row_html(e):
    c, t = status(e)
    rl = res_link(e) if e['past'] else ''
    d = e['start']
    day = ('%d–%d' % (d.day, e['end'].day)) if e['end'] != d and e['end'].month == d.month else str(d.day)
    meta = ' · '.join(x for x in [e['city'], e['sport'], ', '.join(e['levels']), ', '.join(e['format'])] if x)
    if not e['past'] and e.get('full'):
        meta += ' · мест нет' + (' (лист ожидания)' if e['full'] == 'wait' else '')
    elif not e['past'] and e.get('reg_from') and e['reg_from'] > TODAY:
        meta += ' · регистрация с ' + fdate(e['reg_from'], False)
    return ('<li class="row%s" data-reg="' + reg_state(e) + '"><div class="day">%s<small>%s</small></div><div>%s<a class="t" href="%s">%s</a>'
            '<div class="meta">%s</div></div>%s</li>') % (
        ' promo' if e.get('promo') else '', E(day), E(MONTHS[d.month - 1][:3] + ' ' + str(d.year)),
        '<span class="pbadge">★ Рекомендуем</span><br>' if e.get('promo') else '', ev_url(e), E(e['title']), E(meta),
        ('<a class="st ok res" data-goal="results_click" href="%s"%s>Результаты</a>' % (E(rl), '' if rl.startswith('https://thepolygon.ru/') else ' target="_blank" rel="nofollow noopener"'))
        if rl else '<span class="st %s">%s</span>' % (c, E(t)))


def row_img(e):
    """Строка списка с афишей/логотипом турнира — для страниц организаторов."""
    th = ('<img class="thumb" src="%s" alt="" loading="lazy" decoding="async">' % E(gimg(e['img'], 120, 120))) if e.get('img') else \
        '<span class="thumb none s-%s">%s</span>' % SPORT_BADGE.get(e.get('sport'), ('x', 'П'))
    return re.sub(r'^<li class="row([^"]*)">', lambda m: '<li class="row wi%s"><a class="thumbl" href="%s" tabindex="-1" aria-hidden="true">%s</a>' % (m.group(1), ev_url(e), th), row_html(e), count=1)


def promo_card(e):
    """Крупная карточка для блока «Рекомендуем» на главной."""
    reg = e['reg'] or e['link']
    where = 'онлайн' if e['online'] else e['city']
    facts = [frange(e['start'], e['end']) + ' · ' + where, ' · '.join(x for x in [e['sport'], ', '.join(e['format']), ', '.join(e['levels'])] if x)]
    if e['fee']:
        facts.append('Взнос: ' + e['fee'])
    pic = ('<img src="%s" alt="Афиша: %s" loading="lazy">' % (E(gimg(e['img'], 480)), E(e['title']))) if e['img'] else '<span class="ph">%s</span>' % E(e['title'][:40])
    btns = reg_btn(e, reg, 'promo_reg') + \
        '<a class="btn ghost" data-goal="promo_open" href="%s">Подробнее</a>' % ev_url(e)
    return ('<article class="pcard"><a class="pimg" href="%s" tabindex="-1" aria-hidden="true">%s</a><div class="pbody"><span class="pbadge">★ Рекомендуем</span>'
            '<a class="t" href="%s">%s</a><div class="meta">%s</div><div class="pacts">%s</div></div></article>') % (
        ev_url(e), pic, ev_url(e), E(e['title']), '<br>'.join(E(x) for x in facts if x), btns)


def list_html(evs, by_month=True, row=None):
    row = row or row_img   # все списки — с миниатюрой афиши (нет картинки — заглушка)
    if not evs:
        return '<p class="lead">Пока нет турниров. Загляните позже или подпишитесь на <a href="%s">Telegram-канал</a>.</p>' % TG
    if not by_month:
        return '<ul class="list">%s</ul>' % ''.join(row(e) for e in evs)
    out, cur = [], None
    for e in evs:
        k = (e['start'].year, e['start'].month)
        if k != cur:
            if cur:
                out.append('</ul>')
            out.append('<div class="month">%s %d</div><ul class="list">' % (MONTHS_NOM[k[1] - 1], k[0]))
            cur = k
        out.append(row(e))
    out.append('</ul>')
    return ''.join(out)


def cta():
    return ('<div class="cta"><b>Проводите турнир?</b><span class="note">Разместите его в календаре «Полигона» бесплатно — '
            'анонс увидят атлеты по всей России и в Telegram-канале.</span><a class="btn" href="%sorganizers">Разместить турнир</a></div>') % MAIN


def reg_state(e):
    """Регистрация для фильтра в списках: open — ещё можно записаться, soon — закрывается в ближайшие 7 дней,
    wait — ещё не открылась («Регистрация с»), closed — закрыта или мест нет."""
    if e['past'] or (e['deadline'] and e['deadline'] < TODAY) or e.get('full'):
        return 'closed'
    if e.get('reg_from') and e['reg_from'] > TODAY:
        return 'wait'
    if e['deadline'] and (e['deadline'] - TODAY).days <= 7:
        return 'soon'
    return 'open'


def left_txt(d):
    """Сколько осталось до конца дня d (статично, на момент сборки; на странице обновляется скриптом)."""
    n = (d - TODAY).days
    return 'последний день' if n <= 0 else '%d %s' % (n, plural(n, 'день', 'дня', 'дней'))


CD_JS = ('<script>(function(){var el=document.querySelectorAll("[data-dl]");if(!el.length)return;function tick(){var now=Date.now();'
         'el.forEach(function(x){var ms=new Date(x.getAttribute("data-dl")).getTime()-now,b=x.querySelector("b");if(!b)return;'
         'if(ms<=0){b.textContent="регистрация закрыта";return}var m=Math.floor(ms/6e4),d=Math.floor(m/1440),h=Math.floor(m%1440/60),mi=m%60;'
         'b.textContent=(d?d+" д ":"")+(d||h?h+" ч ":"")+mi+" мин";});}tick();setInterval(tick,3e4);})();</script>')


def tiles_html(e, reg):
    """Шапка страницы турнира: даты, место (с маршрутом), взнос, регистрация."""
    n = (e['end'] - e['start']).days + 1
    t = [('Даты', frange(e['start'], e['end']), WEEKDAYS[e['start'].weekday()] + (', %d %s' % (n, plural(n, 'день', 'дня', 'дней')) if n > 1 else ', один день'), '', '')]
    if e['online']:
        t.append(('Где', 'Онлайн', 'отбор и результаты по видео' if not e['place'] else e['place'], '', ''))
    else:
        place = e['place'] if (not e['place'] or e['city_short'].lower() in e['place'].lower()) else e['place'] + ', ' + e['city']
        q = '%.6f,%.6f' % e['ll'] if e['ll'] else (place or e['city'])
        route = ('https://www.google.com/maps/search/?api=1&query=' + quote(q)) if e['abroad'] else \
            'https://yandex.ru/maps/?' + (('rtext=~' + q) if e['ll'] else ('text=' + quote(q)))
        t.append(('Где', e['city_short'], place if place and place != e['city_short'] else (e['country'] if e['abroad'] else ''),
                  '<a class="route" data-goal="route_click" href="%s" target="_blank" rel="nofollow noopener">Маршрут в %s →</a>' % (E(route), 'Google Картах' if e['abroad'] else 'Яндекс Картах'), ''))
    t.append(('Взнос', e['fee'] or 'уточняется', '', '', ''))
    if e['past']:
        t.append(('Регистрация', 'Закрыта', 'турнир прошёл', '', ''))
    elif e['deadline'] and e['deadline'] < TODAY:
        t.append(('Регистрация', 'Закрыта', 'была до ' + fdate(e['deadline'], False), '', ''))
    elif e.get('full'):
        t.append(('Регистрация', 'Мест нет', 'можно записаться в лист ожидания' if e['full'] == 'wait' else 'набор закрыт досрочно', '', ' hot'))
    elif e.get('reg_from') and e['reg_from'] > TODAY:
        t.append(('Регистрация', 'откроется ' + fdate(e['reg_from'], False),
                  ('продлится до ' + fdate(e['deadline'], False)) if e['deadline'] else 'дедлайн не объявлен', '', ''))
    elif e['deadline']:
        hot = (e['deadline'] - TODAY).days <= 3
        t.append(('Регистрация' + (' · скоро закрытие' if hot else ''), 'до ' + fdate(e['deadline'], False),
                  '<span class="cd" data-dl="%sT23:59:59+03:00">осталось <b>%s</b></span>' % (e['deadline'].isoformat(), left_txt(e['deadline'])), '', ' hot' if hot else ''))
    else:
        t.append(('Регистрация', 'Открыта' if (reg or lb_reg(e)) else 'Уточняется', 'дедлайн не объявлен', '', ''))
    cell = lambda a, v, s, x, cls: '<div class="%s"><dt>%s</dt><div class="v%s">%s</div>%s%s</div>' % (
        't-reg' + cls if a.startswith('Регистрация') else '', E(a), ' sm' if len(v) > 26 else '', E(v), ('<div class="s">%s</div>' % (s if s.startswith('<span') else E(s))) if s else '', x)
    return '<dl class="tiles">%s</dl>' % ''.join(cell(*c) for c in t)


def event_page(e, city_pages, all_ev):
    c, st = status(e)
    reg = e['reg'] or e['link']
    where = 'онлайн' if e['online'] else e['city']
    title = '%s — %s, %s, %s' % (e['title'], kind_word(e), where, frange(e['start'], e['end']))
    desc = ev_desc(e, where)
    facts = []  # даты, место, взнос и дедлайн — в плитках над текстом
    if visa_note(e):
        facts.append(('Виза для россиян', visa_note(e)))
    if e['qs'] or e['qe']:
        facts.append(('Онлайн-отбор', frange(e['qs'] or e['qe'], e['qe'] or e['qs'])))
    facts.append(('Вид спорта', e['sport']))
    if e['levels']:
        facts.append(('Уровни', ', '.join(e['levels'])))
    if e['format']:
        facts.append(('Формат', ', '.join(e['format'])))
    if e['prize']:
        facts.append(('Призы', e['prize']))
    dl = ''.join('<div><dt>%s</dt><dd>%s</dd></div>' % (E(a), E(b)) for a, b in facts)
    op = ORG_PAGES.get(org_id(e))
    if e['org']:
        dl += '<div><dt>Организатор</dt><dd>%s</dd></div>' % (('<a href="/org/%s/">%s%s</a><br><a href="/org/%s/" style="font-size:14px;color:var(--muted)">Все турниры организатора →</a>' % (op['slug'], ('<img class="dlogo" src="%s" alt="" loading="lazy">' % E(op['logo'])) if op.get('logo') else '', E(op['name']), op['slug'])) if op else E(e['org']))
    acts = []
    lb = lb_for(e)
    if lb:
        # до турнира — обычная кнопка, в дни турнира и после — красная
        acts.append('<a class="btn%s" data-goal="lb_click" href="https://thepolygon.ru/lb/?id=%s">Лидерборд онлайн</a>' % (' ghost' if TODAY < e['start'] else '', E(lb)))
    if e['res']:
        acts.append('<a class="btn" data-goal="results_click" href="%s" target="_blank" rel="nofollow noopener">Результаты</a>' % E(e['res']))
    if not e['past'] and (reg or lb_reg(e)):
        acts.append(reg_btn(e, reg, 'reg_click'))
    fl = follow_html(e)
    if fl:
        acts.append(fl)
    # календарь телефона и «Поделиться» — по одной кнопке в ряд
    acts.append(tools_html(e))
    if e['link'] and (e['past'] or e['link'] != reg):
        acts.append('<a class="srclink" data-goal="org_click" href="%s" target="_blank" rel="nofollow noopener">%s ↗</a>' % (E(e['link']), 'Страница организатора' if e['past'] else 'Источник: анонс организатора'))
    city_link = ('<a href="/goroda/%s/">%s</a> → ' % (slug(e['city_short']), E(e['city_short']))) if slug(e['city_short']) in city_pages else ''
    if e['abroad']:
        city_link = '<a href="/za-rubezhom/">За рубежом</a> → ' + city_link
    # похожие: сначала тот же город, потом тот же вид спорта ближе по дате, потом просто ближайшие (Россия/зарубежье отдельно)
    pool = [x for x in all_ev if not x['past'] and x['id'] != e['id']]
    near = lambda x: abs((x['start'] - e['start']).days)
    more = sorted([x for x in pool if not e['online'] and not x['online'] and x['city_short'] == e['city_short']], key=lambda x: x['start'])[:4]
    if len(more) < 4:
        more += sorted([x for x in pool if x not in more and x['abroad'] == e['abroad'] and x['sport'] == e['sport']], key=near)[:4 - len(more)]
    if len(more) < 4:
        more += sorted([x for x in pool if x not in more and x['abroad'] == e['abroad']], key=near)[:4 - len(more)]
    # промо-турнир ставим первым, если он подходит по виду спорта или городу
    pr = sorted([x for x in pool if x.get('promo') and x['abroad'] == e['abroad'] and (x['sport'] == e['sport'] or x['city_short'] == e['city_short'])], key=near)[:1]
    if pr:
        more = (pr + [x for x in more if x is not pr[0]])[:4]
    og_url = event_og(e)  # своя афиша или нарисованная карточка
    body = ('<div class="crumbs"><a href="/">Все турниры</a> → %s%s</div>'
            '<div class="kicker">%s · %s</div><h1>%s</h1>'
            '<div class="dateline"><span>%s, %s</span><span class="st %s">%s</span></div>%s'
            '<div class="grid"><div class="text">%s</div><aside>%s<dl class="facts">%s</dl><div class="actions">%s'
            '<p class="note">Условия могут меняться — уточняйте у организатора.</p>%s</div>%s</aside></div>'
            '<section><h2>%s</h2>%s</section>%s') % (
        city_link, E(e['title']), E(e['sport']), E(where), E(e['title']),
        E(frange(e['start'], e['end'])), E(where), c, E(st), tiles_html(e, reg) + (CD_JS if (e['deadline'] and not e['past'] and e['deadline'] >= TODAY) else '') + live_html(e, lb),
        linkify(e['descr']) if e['descr'] else '<p class="note">Подробное описание — на странице организатора.</p>',
        ('<img class="poster" src="%s" alt="Афиша: %s" loading="lazy">' % (E(gimg(e['img'], 1000)), E(e['title']))) if e['img'] else
        (('<img class="poster gen" src="%s" alt="%s" loading="lazy" width="1200" height="630">' % (E(og_url), E(e['title']))) if og_url else ''),
        dl, ''.join(acts), ('' if (lb or e['past']) else ('<div class="lbmk"><div><b>Вы организатор этого турнира?</b><span>Подключите онлайн-таблицу бесплатно: судьи вносят результат с телефона, зрители видят счёт прямо на этой странице. Название, дата и категории уже заполнены.</span></div>'
                                                          '<div class="lbmk-b"><a class="btn" href="%s" data-goal="lb_make">Создать лидерборд</a><a class="btn ghost" href="/pro/" data-goal="org_from_event">Как это работает</a></div></div>') % E(lb_make_url(e))), res_form(e) + fix_form(e), 'Похожие турниры' if more else '', list_html(more, False, row_img) if more else '', cta())
    ld = {'@context': 'https://schema.org', '@type': 'SportsEvent', 'name': e['title'], 'sport': e['sport'],
          'startDate': e['start'].isoformat(), 'endDate': e['end'].isoformat(), 'url': SITE + ev_url(e),
          'eventStatus': 'https://schema.org/EventScheduled',
          'eventAttendanceMode': 'https://schema.org/OnlineEventAttendanceMode' if e['online'] else 'https://schema.org/OfflineEventAttendanceMode',
          'description': plain(e['descr'], 500) or title}
    if e['online']:
        ld['location'] = {'@type': 'VirtualLocation', 'url': reg or SITE + ev_url(e)}
    else:
        ld['location'] = {'@type': 'Place', 'name': e['place'] or e['city'],
                          'address': {'@type': 'PostalAddress', 'addressLocality': e['city_short'],
                                      'streetAddress': e['place'] or e['city']}}
        iso = country_iso(e['country'])
        if iso:
            ld['location']['address']['addressCountry'] = iso
    og = og_url
    if og:
        ld['image'] = [og]
    price = fee_offer(e['fee'], e['country'])
    if reg and price:
        # offers — только когда известен взнос: без цены и валюты Google считает разметку неполной
        ld['offers'] = {'@type': 'Offer', 'url': reg, 'availability': 'https://schema.org/SoldOut' if (e['past'] or e.get('full') or (e['deadline'] and e['deadline'] < TODAY))
                        else 'https://schema.org/PreOrder' if (e.get('reg_from') and e['reg_from'] > TODAY) else 'https://schema.org/InStock'}
        ld['offers'].update(price)
        vf = e.get('reg_from') or e.get('listed')
        if vf and vf <= e['start']:
            ld['offers']['validFrom'] = vf.isoformat()
        if e['deadline']:
            ld['offers']['validThrough'] = e['deadline'].isoformat()
    # участники турнира — как исполнители (поле performer у мероприятия)
    ld['performer'] = {'@type': 'PerformingGroup', 'name': 'Участники' + (': ' + ', '.join(e['levels']) if e['levels'] else ' турнира')}
    ld['organizer'] = {'@type': 'Organization', 'name': e['org'] or (BRAND if not e['link'] else urlparse(e['link']).netloc),
                       'url': (SITE + '/org/%s/' % op['slug']) if op else (e['link'] or MAIN)}
    crumbs = {'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
        {'@type': 'ListItem', 'position': 1, 'name': 'Все турниры', 'item': SITE + CAT},
        {'@type': 'ListItem', 'position': 2, 'name': e['title'], 'item': SITE + ev_url(e)}]}
    write(ev_url(e), page(ev_url(e), title + ' | ' + BRAND, desc, body, og, [ld, crumbs]))
    write(ev_url(e) + 'event.ics', ics(e))


def tools_html(e):
    """Две кнопки вместо семи: «В календарь» (iPhone и компьютер — файл .ics, Android — Google Календарь; ниже ссылка на Google)
    и «Поделиться» (на телефоне — системное меню; иначе раскрывается список: Telegram, ВК, WhatsApp, ссылка, сторис)."""
    url = SITE + ev_url(e)
    where = 'онлайн' if e['online'] else e['city']
    text = '%s — %s, %s' % (e['title'], frange(e['start'], e['end']), where)
    q = lambda x: quote(x, safe='')
    links = [('Telegram', 'share_tg', 'https://t.me/share/url?url=%s&text=%s' % (q(url), q(text))),
             ('ВКонтакте', 'share_vk', 'https://vk.com/share.php?url=%s&title=%s' % (q(url), q(text))),
             ('WhatsApp', 'share_wa', 'https://wa.me/?text=%s' % q(text + ' ' + url))]
    story = story_card(e)
    cal = note = ''
    if not e['past']:
        g = gcal_url(e)
        cal = '<a class="btn ghost" data-goal="ics_click" data-gcal="%s" href="%sevent.ics" download="%s.ics">В календарь</a>' % (E(g), ev_url(e), E(e['id']))
        note = '<p class="note tools-note">В календарь — с напоминанием%s. Или <a href="%s" data-goal="gcal_click" target="_blank" rel="nofollow noopener">Google Календарь</a>.</p>' % (
            ' о конце регистрации' if (e['deadline'] and TODAY <= e['deadline'] < e['start']) else ' накануне', E(g))
    share = ('<details class="sharebox"><summary class="btn ghost" data-goal="share_open">Поделиться</summary><div class="share-row">%s'
             '<button class="btn sm ghost" type="button" data-goal="share_copy" data-copy="%s">Скопировать ссылку</button>%s</div></details>') % (
        ''.join('<a class="btn sm ghost" data-goal="%s" href="%s" target="_blank" rel="noopener">%s</a>' % (gl, E(h), tt) for tt, gl, h in links), E(url),
        ('<a class="btn sm ghost" data-goal="story_download" href="%s" download="polygon-%s-story.png">Картинка для сторис</a>' % (E(story), E(e['id']))) if story else '')
    js = ('<script>(function(){var c=document.querySelector("[data-gcal]");if(c&&/Android/i.test(navigator.userAgent)){c.href=c.getAttribute("data-gcal");c.removeAttribute("download");c.target="_blank"}'
          'var s=document.querySelector(".sharebox summary");if(s&&navigator.share&&/Android|iPhone|iPad/i.test(navigator.userAgent)){s.addEventListener("click",function(ev){ev.preventDefault();'
          'navigator.share({title:document.title,text:%s,url:%s}).catch(function(){s.parentNode.open=true})})}'
          'var b=document.querySelector("[data-copy]");if(b)b.addEventListener("click",function(){var u=b.getAttribute("data-copy");'
          'var done=function(){b.textContent="Ссылка скопирована";setTimeout(function(){b.textContent="Скопировать ссылку"},2000)};'
          'if(navigator.clipboard){navigator.clipboard.writeText(u).then(done,function(){prompt("Скопируйте ссылку:",u)})}else{prompt("Скопируйте ссылку:",u)}});})();</script>') % (
        json.dumps(text, ensure_ascii=False), json.dumps(url))
    return '<div class="tools">%s%s</div>%s%s' % (cal, share, note, js)


def gcal_url(e):
    q = lambda x: quote(x, safe='')
    url, reg = SITE + ev_url(e), lb_reg(e) or e['reg'] or e['link']
    where = 'Онлайн' if e['online'] else (e['place'] if e['place'] and e['city_short'].lower() in e['place'].lower() else ', '.join(x for x in [e['place'], e['city']] if x))
    det = [plain(e['descr'], 400)] if e['descr'] else []
    if e['deadline'] and e['deadline'] >= TODAY:
        det.append('Регистрация до %s.' % fdate(e['deadline']))
    if reg:
        det.append('Регистрация: ' + reg)
    det.append('Страница турнира: ' + url)
    return 'https://calendar.google.com/calendar/render?action=TEMPLATE&text=%s&dates=%s/%s&details=%s&location=%s' % (
        q(e['title']), e['start'].strftime('%Y%m%d'), (e['end'] + dt.timedelta(days=1)).strftime('%Y%m%d'), q('\n\n'.join(det)), q(where))


def share_html(e):
    """Кнопки «Поделиться»: Telegram, ВКонтакте, WhatsApp, копирование ссылки и картинка для сторис."""
    url = SITE + ev_url(e)
    story = story_card(e)
    where = 'онлайн' if e['online'] else e['city']
    text = '%s — %s, %s' % (e['title'], frange(e['start'], e['end']), where)
    q = lambda x: quote(x, safe='')
    links = [('Telegram', 'share_tg', 'https://t.me/share/url?url=%s&text=%s' % (q(url), q(text))),
             ('ВКонтакте', 'share_vk', 'https://vk.com/share.php?url=%s&title=%s' % (q(url), q(text))),
             ('WhatsApp', 'share_wa', 'https://wa.me/?text=%s' % q(text + ' ' + url))]
    return ('<div class="share"><h3>' + ('Поделиться' if e['past'] else 'Позвать друзей на старт') + '</h3><div class="share-row">%s'
            '<button class="btn sm ghost" type="button" data-goal="share_copy" data-copy="%s">Скопировать ссылку</button>%s</div></div>'
            '<script>(function(){var b=document.querySelector("[data-copy]");if(!b)return;b.addEventListener("click",function(){var u=b.getAttribute("data-copy");'
            'var done=function(){b.textContent="Ссылка скопирована";setTimeout(function(){b.textContent="Скопировать ссылку"},2000)};'
            'if(navigator.clipboard){navigator.clipboard.writeText(u).then(done,function(){prompt("Скопируйте ссылку:",u)})}else{prompt("Скопируйте ссылку:",u)}});})();</script>') % (
        ''.join('<a class="btn sm ghost" data-goal="%s" href="%s" target="_blank" rel="noopener">%s</a>' % (g, E(h), t) for t, g, h in links), E(url),
        ('<a class="btn sm ghost" data-goal="story_download" href="%s" download="polygon-%s-story.png">Картинка для сторис</a>' % (E(story), E(e['id']))) if story else '')


def res_form(e):
    """Форма «Прислать результаты» — только для прошедших турниров, у которых ещё нет ссылки на результаты."""
    if not e['past'] or e['res'] or not EXEC_URL:
        return ''
    return ('<form class="resform" data-resform action="%s" method="post">'
            '<h3>Знаете, где результаты?</h3><p>Пришлите ссылку на протокол, лидерборд или пост с итогами — добавим её на страницу.</p>'
            '<input type="hidden" name="kind" value="results"><input type="hidden" name="id" value="%s">'
            '<div class="hp"><input name="website" tabindex="-1" autocomplete="off"></div>'
            '<input type="url" name="url" required placeholder="https://…" aria-label="Ссылка на результаты">'
            '<input type="text" name="note" maxlength="200" placeholder="Комментарий (необязательно)" aria-label="Комментарий">'
            '<button class="btn sm" type="submit">Отправить</button></form>'
            '<script>(function(){var f=document.querySelector("[data-resform]");if(!f)return;f.addEventListener("submit",function(ev){ev.preventDefault();'
            'var b=f.querySelector("button");b.disabled=true;fetch(f.action,{method:"POST",mode:"no-cors",body:new URLSearchParams(new FormData(f))})'
            '.then(function(){f.innerHTML=\'<p class="ok">Спасибо! Ссылка ушла на проверку и скоро появится на странице.</p>\';'
            'try{if(window.ym)ym(%s,"reachGoal","results_sent")}catch(e){}})'
            '.catch(function(){b.disabled=false;alert("Не получилось отправить, попробуйте ещё раз.")});});})();</script>') % (
        E(EXEC_URL), E(e['id']), METRIKA_ID)


def fix_form(e):
    """«Нашли неточность?» — свёрнутая форма: что не так + комментарий → «Входящие» и сообщение админу в Telegram."""
    if not EXEC_URL:
        return ''
    opts = ['Дата', 'Место', 'Взнос', 'Регистрация или ссылка', 'Уровни или категории', 'Турнир отменён или перенесён', 'Другое']
    return ('<details class="fixform"><summary>Нашли неточность?</summary>'
            '<form data-fixform action="%s" method="post">'
            '<p>Подскажите, что изменилось, — проверим и поправим страницу.</p>'
            '<input type="hidden" name="kind" value="fix"><input type="hidden" name="id" value="%s">'
            '<div class="hp"><input name="website" tabindex="-1" autocomplete="off"></div>'
            '<select name="what" aria-label="Что не так">%s</select>'
            '<textarea name="note" required minlength="3" maxlength="500" rows="3" placeholder="Что не так и как правильно" aria-label="Что не так и как правильно"></textarea>'
            '<input type="url" name="url" placeholder="Ссылка на источник (необязательно)" aria-label="Ссылка на источник">'
            '<button class="btn sm" type="submit">Отправить</button></form></details>'
            '<script>(function(){var f=document.querySelector("[data-fixform]");if(!f)return;f.addEventListener("submit",function(ev){ev.preventDefault();'
            'var b=f.querySelector("button");b.disabled=true;fetch(f.action,{method:"POST",mode:"no-cors",body:new URLSearchParams(new FormData(f))})'
            '.then(function(){f.innerHTML=\'<p class="ok">Спасибо! Проверим и поправим.</p>\';try{if(window.ym)ym(%s,"reachGoal","fix_sent")}catch(e){}})'
            '.catch(function(){b.disabled=false;alert("Не получилось отправить, попробуйте ещё раз.")});});})();</script>') % (
        E(EXEC_URL), E(e['id']), ''.join('<option>%s</option>' % E(o) for o in opts), METRIKA_ID)


def follow_html(e):
    """«Следить за турниром»: бот в Telegram пишет об открытии регистрации, дедлайне, комплексах, итогах и новом турнире организатора."""
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', e['id']):
        return ''
    if e['past']:
        if not e['org']:
            return ''
        label, what = 'Сообщить о следующем турнире', 'Бот напишет, когда «%s» объявит новый турнир.' % E(e['org'])
    else:
        label = 'Следить за турниром'
        what = 'Бот в Telegram напишет о регистрации, комплексах и итогах.'
    return ('<a class="btn ghost follow" data-goal="follow_click" href="https://t.me/%s?start=f_%s" target="_blank" rel="noopener">'
            '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>%s</a>'
            '<p class="note follow-note" data-follow="%s" title="Не подписалось? Пришлите боту ссылку на эту страницу.">%s</p>' % (BOT, E(e['id']), label, E(e['id']), what)) + FOLLOW_JS


FOLLOW_JS = ('<script>(function(){var n=document.querySelector("[data-follow]");if(!n)return;fetch("/lb-data/_follow.json",{cache:"no-store"})'
             '.then(function(r){return r.ok?r.json():null}).then(function(j){var c=j&&j.t&&j.t[n.getAttribute("data-follow")];'
             'if(c>=3){var b=document.createElement("b");b.textContent=" Уже следят: "+c+".";n.appendChild(b)}}).catch(function(){})})()</script>')


def remind_kind(e):
    """Что напоминать ботом: 'deadline' — конец регистрации, 'start' — старт; '' — нечего."""
    if e['past'] or not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', e['id']):
        return ''
    if e['deadline'] and e['deadline'] >= TODAY:
        return 'deadline'
    return 'start' if e['start'] > TODAY else ''


def cal_html(e):
    """«Добавить в календарь»: Google Календарь ссылкой, остальные (Apple, Outlook, Яндекс) — файлом .ics."""
    if e['past']:
        return ''
    q = lambda x: quote(x, safe='')
    url, reg = SITE + ev_url(e), lb_reg(e) or e['reg'] or e['link']
    where = 'Онлайн' if e['online'] else (e['place'] if e['place'] and e['city_short'].lower() in e['place'].lower() else ', '.join(x for x in [e['place'], e['city']] if x))
    det = [plain(e['descr'], 400)] if e['descr'] else []
    if e['deadline'] and e['deadline'] >= TODAY:
        det.append('Регистрация до %s.' % fdate(e['deadline']))
    if reg:
        det.append('Регистрация: ' + reg)
    det.append('Страница турнира: ' + url)
    g = 'https://calendar.google.com/calendar/render?action=TEMPLATE&text=%s&dates=%s/%s&details=%s&location=%s' % (
        q(e['title']), e['start'].strftime('%Y%m%d'), (e['end'] + dt.timedelta(days=1)).strftime('%Y%m%d'), q('\n\n'.join(det)), q(where))
    return ('<div class="share"><h3>Добавить в календарь</h3><div class="share-row">'
            '<a class="btn sm ghost" data-goal="gcal_click" href="%s" target="_blank" rel="nofollow noopener">Google Календарь</a>'
            '<a class="btn sm ghost" data-goal="ics_click" href="%sevent.ics" download="%s.ics">Apple, Outlook, Яндекс</a></div>'
            '<p class="note" style="margin:6px 0 0">%s</p></div>') % (
        E(g), ev_url(e), E(e['id']),
        'Файл .ics добавит турнир и отдельной записью — последний день регистрации, с напоминанием накануне.' if (e['deadline'] and TODAY <= e['deadline'] < e['start']) else 'Напоминание придёт за день до старта.')


def ics(e):
    def esc(s):
        return str(s or '').replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\n', '\\n')
    stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    url = SITE + ev_url(e)
    reg = lb_reg(e) or e['reg'] or e['link']
    where = 'Онлайн' if e['online'] else (e['place'] if e['place'] and e['city_short'].lower() in e['place'].lower() else ', '.join(x for x in [e['place'], e['city']] if x))

    def alarm(text, trig):
        return ['BEGIN:VALARM', 'ACTION:DISPLAY', 'DESCRIPTION:%s' % esc(text), 'TRIGGER:%s' % trig, 'END:VALARM']
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//thepolygon.ru//pages//RU', 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH', 'BEGIN:VEVENT',
             'UID:%s@thepolygon.ru' % e['id'], 'DTSTAMP:%s' % stamp,
             'DTSTART;VALUE=DATE:%s' % e['start'].strftime('%Y%m%d'),
             'DTEND;VALUE=DATE:%s' % (e['end'] + dt.timedelta(days=1)).strftime('%Y%m%d'),
             'SUMMARY:%s' % esc(e['title']), 'LOCATION:%s' % esc(where),
             'URL:%s' % url, 'DESCRIPTION:%s' % esc(plain(e['descr'], 600) + ('\nРегистрация: ' + reg if reg else '') + '\n' + url)]
    lines += alarm('Завтра: ' + e['title'], '-PT15H') + ['END:VEVENT']
    if e['deadline'] and TODAY <= e['deadline'] < e['start']:
        lines += ['BEGIN:VEVENT', 'UID:%s-deadline@thepolygon.ru' % e['id'], 'DTSTAMP:%s' % stamp,
                  'DTSTART;VALUE=DATE:%s' % e['deadline'].strftime('%Y%m%d'),
                  'DTEND;VALUE=DATE:%s' % (e['deadline'] + dt.timedelta(days=1)).strftime('%Y%m%d'),
                  'SUMMARY:%s' % esc('Последний день регистрации: ' + e['title']), 'URL:%s' % (reg or url),
                  'DESCRIPTION:%s' % esc(('Регистрация: ' + reg + '\n' if reg else '') + 'Страница турнира: ' + url)]
        lines += alarm('Завтра закрывается регистрация: ' + e['title'], '-PT15H') + ['END:VEVENT']
    lines.append('END:VCALENDAR')
    out = []
    for ln in lines:  # RFC 5545: строки не длиннее 75 байт, перенос с пробелом
        b = ln.encode('utf-8')
        while len(b) > 75:
            cut = 75
            while cut and (b[cut] & 0xC0) == 0x80:
                cut -= 1
            out.append(b[:cut].decode('utf-8'))
            b = b' ' + b[cut:]
        out.append(b.decode('utf-8'))
    return '\r\n'.join(out) + '\r\n'


# ---------------- картинка для сторис 1080×1920 ----------------
def story_card(e):
    """Вертикальная карточка турнира для сторис VK/Telegram/Instagram. Только для предстоящих турниров."""
    if Image is None or e['past']:
        return ''
    path = '/story/%s.png' % e['id']
    if path in _STORIES:
        return path
    W, H, PAD = 1080, 1920, 96
    red, ink, muted, rule = (226, 11, 45), (19, 19, 19), (102, 102, 102), (217, 217, 217)
    img = Image.new('RGB', (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 24, H], fill=red)
    top = 250  # верх и низ сторис закрывает интерфейс приложения
    d.text((PAD, top), 'ПОЛИГОН', font=_font(76, 700), fill=ink)
    d.text((W - PAD, top + 26), 'КАЛЕНДАРЬ ТУРНИРОВ', font=_font(30, 500), fill=muted, anchor='ra')
    y = top + 130
    d.rectangle([PAD, y, W - PAD, y + 6], fill=ink)
    y += 56
    d.text((PAD, y), (e['sport'] or 'Соревнования').upper(), font=_font(44, 500), fill=red)
    y += 84
    title = e['title'].upper()
    for size in (132, 118, 104, 94, 84, 76, 68, 60):
        f = _font(size, 600)
        lines = _wrap(d, title, f, W - 2 * PAD)
        lh = int(size * 1.06)
        if len(lines) * lh <= 520:
            break
    lines = lines[:max(1, 520 // lh)]
    for ln in lines:
        d.text((PAD, y), ln, font=f, fill=ink)
        y += lh
    y += 40
    d.text((PAD, y), frange(e['start'], e['end']).upper(), font=_font(66, 600), fill=red)
    y += 84
    where = 'Онлайн' if e['online'] else (e['place'] if e['place'] and e['city_short'].lower() in e['place'].lower() else ', '.join(x for x in [e['city'], e['place']] if x))
    for ln in _wrap(d, where, _font(42, 400), W - 2 * PAD)[:2]:
        d.text((PAD, y), ln, font=_font(42, 400), fill=ink)
        y += 54
    rows = [('Взнос', e['fee'] or 'уточняется')]
    if e['deadline'] and e['deadline'] >= TODAY:
        rows.append(('Регистрация до', fdate(e['deadline'])))
    if e['levels']:
        rows.append(('Уровни', ', '.join(e['levels'])))
    band = H - 470
    y += 22
    for lbl, val in rows:
        vl = _wrap(d, _rub(val, _font(42, 500)), _font(42, 500), W - 2 * PAD)[:2]
        need = 26 + 44 + len(vl) * 52
        if y + need > band - 30:
            break
        d.rectangle([PAD, y, W - PAD, y + 2], fill=rule)
        y += 22
        d.text((PAD, y), lbl.upper(), font=_font(30, 500), fill=muted)
        y += 44
        for ln in vl:
            d.text((PAD, y), ln, font=_font(42, 500), fill=ink)
            y += 52
    d.rectangle([0, band, W, band + 200], fill=red)
    d.text((PAD, band + 62), 'ПОДРОБНОСТИ И РЕГИСТРАЦИЯ', font=_font(48, 600), fill=(255, 255, 255), anchor='lm')
    host = urlparse(SITE).netloc
    d.text((PAD, band + 140), host + ev_url(e).rstrip('/'), font=_font(38, 400), fill=(255, 255, 255), anchor='lm')
    full = os.path.join(OUT, path.strip('/'))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    img.quantize(colors=32, method=Image.Quantize.MEDIANCUT).save(full, optimize=True)
    _STORIES.add(path)
    return path


_STORIES = set()


# ---------------- организаторы ----------------
ORG_PAGES = {}  # ключ организатора → {'slug', 'name', 'events', 'home', 'logo'}
LOGOS = {}      # ключ организатора → ссылка на логотип (лист «Организаторы» в таблице)
LBS = {}        # (название, дата) → id лидерборда на thepolygon.ru/lb/
LBMAP = {}      # id турнира → {'lb': id лидерборда, 'reg': ссылка на запись} — для всплывающей карточки на главной
LBREG = {}      # id лидерборда → 'open' или дата «запись до», если в лидерборде открыта запись


def load_logos():
    """Логотипы организаторов из листа «Организаторы» (через скрипт таблицы). Не загрузились — страницы просто без логотипов."""
    LOGOS.clear()
    try:
        if os.environ.get('POLYGON_LOGOS') and os.path.exists(os.environ['POLYGON_LOGOS']):
            text = open(os.environ['POLYGON_LOGOS'], encoding='utf-8-sig').read()
        else:
            req = urllib.request.Request(EXEC_URL + '?logos=1', headers={'User-Agent': 'Mozilla/5.0 polygon-pages'})
            with urllib.request.urlopen(req, timeout=60) as r:
                text = r.read().decode('utf-8-sig')
        rows = list(csv.reader(io.StringIO(text)))
        if not rows or rows[0][:1] != ['Организатор']:
            return
        for r in rows[1:]:
            if len(r) > 2 and r[0].strip() and url_ok(r[2]):
                LOGOS[_orgnorm(r[0])] = url_ok(r[2])
    except Exception as ex:
        print('Логотипы не загрузились:', ex)


def _lbnorm(s):
    return re.sub(r'[^0-9a-zа-яё]+', ' ', (s or '').casefold().replace('ё', 'е')).strip()


def load_lbs():
    """Список лидербордов (скрипт таблицы, ?lbs=1). Турнир связывается с лидербордом по названию и дате."""
    LBS.clear()
    LBREG.clear()
    try:
        req = urllib.request.Request(EXEC_URL + '?lbs=1', headers={'User-Agent': 'Mozilla/5.0 polygon-pages'})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.loads(r.read().decode('utf-8-sig'))
        for x in data if isinstance(data, list) else []:
            if re.fullmatch(r'[a-z0-9-]{1,60}', str(x.get('id', ''))) and x.get('name'):
                LBS[(_lbnorm(x['name']), str(x.get('date') or ''))] = x['id']
                if x.get('reg'):
                    LBREG[x['id']] = str(x['reg'])
    except Exception as ex:
        print('Лидерборды не загрузились:', ex)


def lb_for(e):
    n = _lbnorm(e['title'])
    hit = LBS.get((n, e['start'].isoformat())) or LBS.get((n, ''))
    if hit:
        return hit
    # итоги подвели — в «Ссылке на результаты» адрес лидерборда Полигона
    m = re.match(r'https?://(?:www\.)?thepolygon\.ru/lb/\?(?:id=)?([a-z0-9-]{1,60})(?:[&#]|$)', e.get('res') or '')
    return m.group(1) if m and not m.group(1).startswith('proba-') else ''


# Живая таблица на странице турнира: с первого дня турнира — «Таблица онлайн», после — «Итоги».
# Таблица — сам лидерборд в режиме embed (топ-10, «Показать всех», поиск себя); высоту присылает он сам.
LIVE_JS = ('<script>(function(){var b=document.getElementById("lbLive");if(!b)return;var d=new Date(),t=d.getFullYear()+"-"+("0"+(d.getMonth()+1)).slice(-2)+"-"+("0"+d.getDate()).slice(-2);'
           'if(t<b.dataset.s)return;var on=t<=b.dataset.e;b.hidden=false;b.classList.toggle("on",on);b.querySelector("h2").textContent=on?"Таблица онлайн":"Итоги";'
           'var f=document.createElement("iframe");f.src="/lb/?"+encodeURIComponent(b.dataset.lb)+"&embed=1";f.title="Таблица результатов турнира";f.loading="lazy";b.appendChild(f);'
           'addEventListener("message",function(m){var x=m.data;if(m.origin!==location.origin||!x||x.lb!==b.dataset.lb)return;'
           'if(x.lbh)f.style.height=Math.max(160,Math.min(30000,+x.lbh||0))+"px";'
           'if(x.lbtop)b.scrollIntoView({block:"start",behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"})})})();</script>')


def live_html(e, lb):
    if not lb:
        return ''
    return ('<section class="lblive" id="lbLive" data-lb="%s" data-s="%s" data-e="%s" hidden><div class="lbh"><h2>Таблица онлайн</h2>'
            '<span class="lbon"><i></i>Идёт сейчас</span></div></section>' % (E(lb), e['start'].isoformat(), e['end'].isoformat())) + LIVE_JS


def lb_reg(e):
    """Ссылка на запись в лидерборде Полигона, если организатор открыл там запись (и срок не прошёл)."""
    lb = lb_for(e)
    r = LBREG.get(lb or '')
    if not r or (r != 'open' and r < TODAY.isoformat()):
        return ''
    return 'https://thepolygon.ru/lb/?%s#reg' % lb


def lb_make_url(e):
    """Ссылка «создать лидерборд» с данными из карточки: название, дата, город и категории (уровни × формат)."""
    q = {'new': 'hyrox' if e['sport'] == 'Фитнес-гонка' else 't', 'n': e['title'], 'd': e['start'].isoformat()}
    if not e['online']:
        q['c'] = e['city_short']
    if e['sport'] != 'Фитнес-гонка':
        fm = ' '.join(e['format']).lower()
        kinds = []
        if 'личн' in fm or not fm:
            kinds += ['Мужчины', 'Женщины']
        if 'пар' in fm or 'двой' in fm:
            kinds.append('Пары')
        if 'команд' in fm:
            kinds.append('Команды')
        divs = [(lv + ' · ' + k) if lv else k for lv in (e['levels'] or ['']) for k in kinds][:16]
        if divs:
            q['dv'] = '|'.join(divs)
    return 'https://thepolygon.ru/lb/?' + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)


def reg_btn(e, reg, goal, cls='btn'):
    """Кнопка «Регистрация»: при открытой записи в лидерборде — туда, иначе на ссылку организатора."""
    lr = lb_reg(e)
    if lr:
        return '<a class="%s" data-goal="%s" href="%s">Регистрация</a>' % (cls, goal, E(lr))
    return ('<a class="%s" data-goal="%s" href="%s" target="_blank" rel="nofollow noopener">Регистрация</a>' % (cls, goal, E(reg))) if reg else ''


def _orgnorm(s):
    return re.sub(r'[«»"\'“”„]', '', s or '').strip().casefold()


def org_id(e):
    return _orgnorm(e.get('org'))


def org_home(link):
    """Главная страница организатора по ссылке на анонс: группа VK, канал Telegram или сайт."""
    u = urlparse(link or '')
    host = re.sub(r'^(www\.|m\.)', '', u.netloc.lower())
    seg = u.path.strip('/').split('/')[0] if u.path.strip('/') else ''
    if host in ('vk.com', 'vk.ru'):
        m = re.match(r'wall-(\d+)_', seg)
        if m:
            return 'https://vk.com/club' + m.group(1)
        return ('https://vk.com/' + seg) if seg and not seg.startswith('wall') else ''
    if host in ('t.me', 'telegram.me'):
        return ('https://t.me/' + seg) if seg and seg not in ('s', 'joinchat') and not seg.startswith('+') else ''
    if host and host not in ('forms.yandex.ru', 'forms.gle', 'docs.google.com', 'timepad.ru', 'circle21.events', 'circle21.app', 'sorevi.ru', 'orgeo.ru', 'competitioncorner.net'):
        return '%s://%s/' % (u.scheme or 'https', u.netloc)
    return ''


def collect_orgs(events):
    groups = defaultdict(list)
    for e in events:
        if org_id(e):
            groups[org_id(e)].append(e)
    used = set()
    for k, evs in sorted(groups.items(), key=lambda x: -len(x[1])):
        if len(evs) < 2:
            continue
        names = defaultdict(int)
        homes = defaultdict(int)
        for e in evs:
            names[e['org']] += 1
            h = org_home(e['link'])
            if h:
                homes[h] += 1
        name = max(names.items(), key=lambda x: x[1])[0]
        sl = slug(name)[:60].strip('-') or 'org'
        base, i = sl, 2
        while sl in used:
            sl, i = '%s-%d' % (base, i), i + 1
        used.add(sl)
        ORG_PAGES[k] = {'slug': sl, 'name': name, 'events': evs, 'home': max(homes.items(), key=lambda x: x[1])[0] if homes else '', 'logo': LOGOS.get(k, '')}


def org_page(o):
    evs = o['events']
    up = [e for e in evs if not e['past']]
    past = sorted([e for e in evs if e['past']], key=lambda e: e['start'], reverse=True)
    nres = sum(1 for e in past if e['res'])
    cities = sorted({e['city_short'] for e in evs if not e['online'] and e['city'] != 'Город уточняется'})
    sports = sorted({e['sport'] for e in evs if e['sport']})
    years = sorted({e['start'].year for e in evs})
    yrs = str(years[0]) if len(years) == 1 else '%d–%d' % (years[0], years[-1])
    tw = lambda n: '%d %s' % (n, plural(n, 'турнир', 'турнира', 'турниров'))
    lead = '%s в календаре «Полигона» (%s): %s%s. %s.' % (
        tw(len(evs)), yrs, ', '.join(sports).lower() or 'соревнования',
        (' — ' + ', '.join(cities[:6]) + ('…' if len(cities) > 6 else '')) if cities else '',
        ('Предстоящих: %d' % len(up)) if up else 'Предстоящих турниров пока нет — следите за анонсами')
    if nres:
        lead += ' С протоколами результатов: %d.' % nres
    home = ('<p><a class="btn ghost sm" data-goal="org_click" href="%s" target="_blank" rel="nofollow noopener">Страница организатора ↗</a></p>' % E(o['home'])) if o['home'] else ''
    head = '<div class="kicker">Организатор</div><h1>%s</h1>' % E(o['name'])
    if o.get('logo'):
        head = '<div class="orghead"><img class="orglogo" src="%s" alt="Логотип: %s" width="104" height="104"><div>%s</div></div>' % (E(o['logo']), E(o['name']), head)
    body = ('<div class="crumbs"><a href="/">Все турниры</a> → <a href="/org/">Организаторы</a></div>'
            '%s<p class="lead">%s</p>%s') % (head, E(lead), home)
    body += '<section><h2>Предстоящие · %d</h2>%s</section>' % (len(up), list_html(up, row=row_img) if up else '<p class="note">Новых анонсов пока нет.</p>')
    if past:
        body += '<section><h2>Прошедшие · %d</h2>%s</section>' % (len(past), list_html(past, False, row_img))
    body += cta()
    path = '/org/%s/' % o['slug']
    ld = {'@context': 'https://schema.org', '@type': 'Organization', 'name': o['name'], 'url': SITE + path}
    if o.get('logo'):
        ld['logo'] = o['logo']
    if o['home']:
        ld['sameAs'] = [o['home']]
    ld_events = {'@context': 'https://schema.org', '@type': 'ItemList', 'itemListElement': [
        {'@type': 'ListItem', 'position': i + 1, 'url': SITE + ev_url(e), 'name': e['title']} for i, e in enumerate((up + past)[:50])]}
    og = og_card('/og/org-%s.png' % o['slug'], 'Организатор', o['name'], ('%s впереди' % tw(len(up))) if up else tw(len(evs)) + ' в календаре')
    desc = 'Все турниры организатора «%s»: %s. Даты, города, регистрация и результаты.' % (o['name'], tw(len(evs)))
    write(path, page(path, '%s — турниры и результаты | %s' % (o['name'], BRAND), desc, body, og, [ld, ld_events]))
    return path


def orgs_index():
    items = sorted(ORG_PAGES.values(), key=lambda o: (-sum(1 for e in o['events'] if not e['past']), -len(o['events']), o['name'].casefold()))
    rows = ''.join('<li class="row"><div class="day">%d<small>%s</small></div><div><a class="t" href="/org/%s/">%s%s</a><div class="meta">%s</div></div>'
                   '<span class="st %s">%s</span></li>' % (
                       len(o['events']), plural(len(o['events']), 'турнир', 'турнира', 'турниров'), o['slug'],
                       ('<img class="ologo" src="%s" alt="" loading="lazy">' % E(o['logo'])) if o.get('logo') else '', E(o['name']),
                       E(' · '.join(x for x in [', '.join(sorted({e['city_short'] for e in o['events'] if not e['online'] and e['city'] != 'Город уточняется'})[:4]),
                                                 ', '.join(sorted({e['sport'] for e in o['events']}))] if x)),
                       'hot' if any(not e['past'] for e in o['events']) else 'off',
                       ('%d впереди' % sum(1 for e in o['events'] if not e['past'])) if any(not e['past'] for e in o['events']) else 'архив')
                   for o in items)
    body = ('<div class="crumbs"><a href="/">Все турниры</a></div><h1>Организаторы турниров</h1>'
            '<p class="lead">Клубы и команды, которые проводят соревнования по кроссфиту, функциональному многоборью и ГТО, — %d %s. '
            'На странице организатора все его турниры: предстоящие, прошедшие и результаты.</p><ul class="list">%s</ul>%s') % (
        len(items), plural(len(items), 'организатор', 'организатора', 'организаторов'), rows, cta())
    write('/org/', page('/org/', 'Организаторы соревнований по кроссфиту и функциональному многоборью | ' + BRAND,
                        'Клубы и организаторы турниров по кроссфиту, функциональному многоборью и ГТО: все их соревнования и результаты.', body, noindex=not items))


def res_row(e):
    """Строка для страницы «Результаты»: название ведёт на страницу турнира, справа — ссылка прямо на протокол."""
    d, end = e['start'], e['end']
    day = ('%d–%d' % (d.day, end.day)) if end != d and end.month == d.month else str(d.day)
    where = 'онлайн' if e['online'] else e['city']
    meta = ' · '.join(x for x in [where, e['sport'], ', '.join(e['levels'])] if x)
    return ('<li class="row" data-sport="%s"><div class="day">%s<small>%s</small></div><div><a class="t" href="%s">%s</a>'
            '<div class="meta">%s</div></div><a class="st ok res" data-goal="results_click" href="%s" target="_blank" rel="nofollow noopener">Результаты ↗</a></li>') % (
        E(e['sport']), E(day), E(MONTHS[d.month - 1][:3] + ' ' + str(d.year)), ev_url(e), E(e['title']), E(meta), E(e['res']))


def results_page(events):
    res = sorted([e for e in events if e['past'] and e.get('res')], key=lambda e: (e['end'], e['start']), reverse=True)
    n = len(res)
    sports = defaultdict(int)
    for e in res:
        sports[e['sport']] += 1
    chips = ''
    if len(sports) > 1:
        chips = ('<div class="chips" data-resfilter><button type="button" data-sp="" aria-pressed="true">Все<span>%d</span></button>%s</div>' % (n, ''.join(
            '<button type="button" data-sp="%s" aria-pressed="false">%s<span>%d</span></button>' % (E(sp), E(sp), c) for sp, c in sorted(sports.items(), key=lambda x: -x[1]))))
    js = ('<script>(function(){var b=document.querySelector("[data-resfilter]");if(!b)return;b.addEventListener("click",function(ev){var t=ev.target.closest("button");if(!t)return;'
          'var sp=t.getAttribute("data-sp");b.querySelectorAll("button").forEach(function(x){x.setAttribute("aria-pressed",x===t)});'
          'document.querySelectorAll(".list .row").forEach(function(r){r.hidden=!!sp&&r.getAttribute("data-sport")!==sp});'
          'document.querySelectorAll(".month").forEach(function(m){var l=m.nextElementSibling,v=l&&[].some.call(l.children,function(r){return!r.hidden});m.hidden=!v;if(l)l.hidden=!v});});})();</script>')
    lead = ('Протоколы, лидерборды и итоги прошедших соревнований по кроссфиту, функциональному многоборью и ГТО из календаря «Полигона» — %d %s. '
            'Название ведёт на страницу турнира, кнопка «Результаты» — сразу на протокол организатора.') % (n, plural(n, 'турнир', 'турнира', 'турниров'))
    body = ('<div class="crumbs"><a href="/">Все турниры</a> → <a href="/arhiv/">Архив</a></div><h1>Результаты соревнований</h1><p class="lead">%s</p>%s%s'
            '<p class="note" style="margin-top:28px">Нет результатов вашего турнира? Откройте его страницу в <a href="/arhiv/">архиве</a> и пришлите ссылку через форму «Знаете, где результаты?».</p>%s%s') % (
        E(lead), chips, list_html(res, True, res_row), cta(), js)
    items = {'@context': 'https://schema.org', '@type': 'ItemList', 'itemListElement': [
        {'@type': 'ListItem', 'position': i + 1, 'url': SITE + ev_url(e), 'name': e['title']} for i, e in enumerate(res[:100])]}
    og = og_card('/og/rezultaty.png', 'Календарь «Полигона»', 'Результаты соревнований', '%d %s с протоколами' % (n, plural(n, 'турнир', 'турнира', 'турниров'))) if n else ''
    write('/rezultaty/', page('/rezultaty/', 'Результаты соревнований по кроссфиту и функциональному многоборью %d | %s' % (TODAY.year, BRAND),
                              'Протоколы и лидерборды прошедших турниров по кроссфиту, функциональному многоборью и ГТО: %d %s.' % (n, plural(n, 'турнир', 'турнира', 'турниров')),
                              body, og, [items], noindex=not n))
    return n


def org_key(e):
    """Грубый ключ организатора по ссылке: группа VK/канал TG/домен сайта."""
    u = urlparse(e['link'] or '')
    host = u.netloc.lower().replace('www.', '').replace('m.vk.', 'vk.').replace('vk.ru', 'vk.com')
    if not host:
        return ''
    seg = u.path.strip('/').split('/')[0] if u.path.strip('/') else ''
    if host in ('vk.com', 't.me'):
        m = re.match(r'wall(-?\d+)_', seg)
        return host + '/' + (m.group(1) if m else seg.lower())
    if host == 'circle21.events':
        host = 'circle21.app'
    if host in ('forms.yandex.ru', 'forms.gle', 'docs.google.com', 'timepad.ru', 'circle21.app', 'sorevi.ru', 'necrossfit.ru', 'orgeo.ru'):
        return host + '/' + (seg.lower() if host in ('sorevi.ru', 'circle21.app') else e['title'].lower())
    return host


def itogi_page(events, year):
    yr = [e for e in events if e['start'].year == year]
    if not yr:
        return 0
    done = [e for e in yr if e['past']]
    ru = [e for e in yr if not e['abroad']]
    ab = [e for e in yr if e['abroad']]
    cities = defaultdict(int)
    for e in ru:
        if not e['online'] and e['city'] != 'Город уточняется':
            cities[e['city_short']] += 1
    countries = defaultdict(int)
    for e in ab:
        countries[(e['country'] or e['city'].split(',')[-1]).strip() or 'другие'] += 1
    sports = defaultdict(int)
    for e in yr:
        sports[e['sport'] or 'другое'] += 1
    months = [0] * 12
    for e in yr:
        months[e['start'].month - 1] += 1
    levels = defaultdict(int)
    for e in yr:
        for lv in e['levels']:
            levels[lv] += 1
    orgs = {k for k in (org_key(e) for e in yr) if k}
    nres = sum(1 for e in done if e.get('res'))
    kids = sum(1 for e in yr if 'Дети и подростки' in e['levels'])
    online = sum(1 for e in yr if e['online'] or e['qs'] or e['qe'])
    busiest = max(range(12), key=lambda i: months[i])
    top_c = sorted(cities.items(), key=lambda x: (-x[1], x[0]))[:12]
    tw = lambda n: '%d %s' % (n, plural(n, 'турнир', 'турнира', 'турниров'))

    def bars(items, total=None):
        mx = max([n for _, n in items] or [1])
        return '<div class="bars">%s</div>' % ''.join(
            '<div class="bar"><span class="bl">%s</span><span class="bt"><i style="width:%d%%"></i></span><b>%d</b></div>' % (lbl, (max(3, round(n * 100 / mx)) if n else 0), n)
            for lbl, n in items)

    stats = [(len(yr), plural(len(yr), 'турнир', 'турнира', 'турниров') + ' в календаре'),
             (len(cities), plural(len(cities), 'город', 'города', 'городов')),
             (len(ab), 'за рубежом'),
             (len(orgs), plural(len(orgs), 'организатор', 'организатора', 'организаторов')),
             (nres, 'с протоколами результатов'),
             (kids, 'с детскими категориями')]
    grid = '<div class="kpis">%s</div>' % ''.join('<div><b>%d</b><span>%s</span></div>' % (n, E(t)) for n, t in stats)
    asof = '' if TODAY.year > year else ' Данные на %s — страница обновляется до конца года.' % fdate(TODAY)
    lead = ('Каким был %d год в календаре «Полигона»: %s, из них прошло — %d. Самый насыщенный месяц — %s (%s).%s') % (
        year, tw(len(yr)), len(done), MONTHS_NOM[busiest].lower(), tw(months[busiest]), asof)
    lvl_order = [lv for lv in LEVELS] + [lv for lv in levels if lv not in LEVELS]
    body = ('<div class="crumbs"><a href="/">Все турниры</a> → <a href="/rezultaty/">Результаты</a></div>'
            '<h1>Итоги %d года</h1><p class="lead">%s</p>%s'
            '<section><h2>По месяцам</h2>%s</section>'
            '<section><h2>Города</h2>%s<p class="note">Онлайн-турниры и турниры с городом «уточняется» не учтены.</p></section>'
            '<section><h2>Вид спорта</h2>%s</section>'
            '<section><h2>Уровни участников</h2>%s<p class="note">Один турнир может быть открыт для нескольких уровней.</p></section>'
            '%s'
            '<section><h2>Ещё цифры</h2><ul class="facts-list"><li>Турниров с онлайн-отбором или онлайн-форматом: <b>%d</b></li>'
            '<li>Прошедших турниров с протоколами на «Полигоне»: <b>%d</b> из %d — <a href="/rezultaty/">все результаты</a></li></ul></section>'
            '<p class="note" style="margin-top:28px">Не нашли свой турнир? <a href="%sorganizers">Разместите его бесплатно</a> — он попадёт в календарь и в итоги следующего года.</p>%s') % (
        year, E(lead), grid,
        bars([(MONTHS_NOM[i][:3], months[i]) for i in range(12)]),
        bars([('<a href="/goroda/%s/">%s</a>' % (slug(c), E(c)), n) for c, n in top_c]) if top_c else '<p class="note">Нет данных.</p>',
        bars([(E(sp), n) for sp, n in sorted(sports.items(), key=lambda x: -x[1])]),
        bars([(E({'Дети и подростки': 'Дети'}.get(lv, lv)), levels[lv]) for lv in lvl_order if levels.get(lv)]),
        ('<section><h2>За рубежом</h2>%s</section>' % bars([(E(c), n) for c, n in sorted(countries.items(), key=lambda x: (-x[1], x[0]))[:8]])) if ab else '',
        online, nres, len(done), MAIN, cta())
    og = og_card('/og/itogi-%d.png' % year, 'Календарь «Полигона»', 'Итоги %d года' % year, '%s · %d %s' % (tw(len(yr)), len(cities), plural(len(cities), 'город', 'города', 'городов')))
    path = '/itogi-%d/' % year
    write(path, page(path, 'Итоги %d года: соревнования по кроссфиту, функциональному многоборью и ГТО | %s' % (year, BRAND),
                     'Сколько турниров по кроссфиту, функциональному многоборью и ГТО прошло в %d году: города, месяцы, виды спорта и уровни.' % year, body, og))
    return len(yr)


REGF_JS = ('<script>(function(){var b=document.querySelector("[data-regfilter]");if(!b)return;var sec=b.closest("section");b.addEventListener("click",function(ev){var t=ev.target.closest("button");if(!t)return;'
           'var r=t.getAttribute("data-r");b.querySelectorAll("button").forEach(function(x){x.setAttribute("aria-pressed",x===t)});'
           'sec.querySelectorAll(".list .row").forEach(function(x){x.hidden=!!r&&r.split(" ").indexOf(x.getAttribute("data-reg"))<0});'
           'sec.querySelectorAll(".month").forEach(function(m){var l=m.nextElementSibling,v=l&&[].some.call(l.children,function(x){return!x.hidden});m.hidden=!v;if(l)l.hidden=!v});});})();</script>')


def listing(path, h1, lead, evs, title, desc, extra='', after=''):
    up = [e for e in evs if not e['past']]
    past = sorted([e for e in evs if e['past']], key=lambda e: e['start'], reverse=True)
    body = '<div class="crumbs"><a href="/">Все турниры</a></div><h1>%s</h1><p class="lead">%s</p>%s' % (E(h1), E(lead), extra)
    nr = {k: sum(1 for e in up if reg_state(e) == k) for k in ('open', 'soon', 'wait')}
    rf = ''
    if up and (nr['open'] + nr['soon'] < len(up) or nr['soon']):
        rf = ('<div class="chips" data-regfilter><button type="button" data-r="" aria-pressed="true">Все<span>%d</span></button>'
              '<button type="button" data-r="open soon" aria-pressed="false">Регистрация открыта<span>%d</span></button>%s</div>' % (
                  len(up), nr['open'] + nr['soon'],
                  (('<button type="button" data-r="soon" aria-pressed="false">Скоро закрытие<span>%d</span></button>' % nr['soon']) if nr['soon'] else '') +
                  (('<button type="button" data-r="wait" aria-pressed="false">Скоро откроется<span>%d</span></button>' % nr['wait']) if nr['wait'] else ''))) + REGF_JS
    body += '<section><h2>Предстоящие · %d</h2>%s%s</section>' % (len(up), rf, list_html(up))
    if past:
        body += '<section><h2>Прошедшие · %d</h2>%s</section>' % (len(past), list_html(past[:60], False))
    body += after + cta()
    items = {'@context': 'https://schema.org', '@type': 'ItemList', 'itemListElement': [
        {'@type': 'ListItem', 'position': i + 1, 'url': SITE + ev_url(e), 'name': e['title']} for i, e in enumerate((up + past)[:50])]}
    og = og_card('/og/%s.png' % (path.strip('/').replace('/', '-') or 'index'), 'Календарь «Полигона»', h1,
                 '%d %s впереди' % (len(up), plural(len(up), 'турнир', 'турнира', 'турниров')) if up else 'Архив турниров') if evs else ''
    write(path, page(path, title, desc, body, og, [items], noindex=not evs))


SEARCH_BODY = r'''<div class="crumbs"><a href="/">Все турниры</a></div><h1>Поиск</h1>
<form class="srch big" action="/poisk/" role="search" onsubmit="return false"><input id="q" type="search" name="q" placeholder="Название турнира или город" aria-label="Поиск" autocomplete="off"></form>
<p class="note" id="sum">Загружаю…</p><div id="res"></div>
<script>
(function () {
  var q = document.getElementById('q'), res = document.getElementById('res'), sum = document.getElementById('sum'), data = null;
  var n = function (s) { return String(s || '').toLowerCase().replace(/ё/g, 'е'); };
  var esc = function (s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); };
  var plural = function (k, a, b, c) { k = Math.abs(k) % 100; var m = k % 10; return (k > 10 && k < 20) ? c : m === 1 ? a : (m >= 2 && m <= 4) ? b : c; };
  var row = function (r) {
    var meta = r.k === 'o' ? [r.n + ' ' + plural(r.n, 'турнир', 'турнира', 'турниров'), r.c] : [r.d, r.c, r.o];
    var st = r.k === 'o' ? '<span class="st off">организатор</span>' : r.p ? '<span class="st off">прошёл</span>' : '<span class="st hot">впереди</span>';
    return '<li class="row sr"><div><a class="t" href="' + esc(r.u) + '">' + esc(r.t) + '</a><div class="meta">' + esc(meta.filter(Boolean).join(' · ')) + '</div></div>' + st + '</li>';
  };
  var block = function (h, list) { return list.length ? '<h2>' + h + ' · ' + list.length + '</h2><ul class="list">' + list.slice(0, 60).map(row).join('') + '</ul>' : ''; };
  function run() {
    var raw = q.value.trim(), v = n(raw);
    try { history.replaceState(null, '', raw ? '?q=' + encodeURIComponent(raw) : location.pathname); } catch (e) {}
    if (!data) return;
    if (v.length < 2) { res.innerHTML = ''; sum.textContent = 'Введите хотя бы две буквы: название турнира, город или год.'; return; }
    var w = v.split(/s+/);
    var hit = data.filter(function (r) { var h = n([r.t, r.c, r.o, r.x, r.d].join(' ')); return w.every(function (x) { return h.indexOf(x) >= 0; }); });
    var org = hit.filter(function (r) { return r.k === 'o'; });
    var up = hit.filter(function (r) { return r.k === 'e' && !r.p; }).sort(function (a, b) { return a.s < b.s ? -1 : 1; });
    var past = hit.filter(function (r) { return r.k === 'e' && r.p; }).sort(function (a, b) { return a.s > b.s ? -1 : 1; });
    sum.textContent = hit.length ? 'Найдено: ' + hit.length : 'Ничего не нашлось. Попробуйте часть названия или город.';
    res.innerHTML = block('Организаторы', org) + block('Предстоящие турниры', up) + block('Прошедшие турниры', past);
  }
  try { q.value = new URLSearchParams(location.search).get('q') || ''; } catch (e) {}
  var top = document.querySelector('.top .srch input'); if (top) top.value = q.value;
  q.addEventListener('input', run);
  fetch('/search.json').then(function (r) { return r.json(); }).then(function (d) { data = d; run(); }).catch(function () { sum.textContent = 'Не удалось загрузить список турниров. Обновите страницу.'; });
})();
</script>'''


# ---------------- тексты страниц городов ----------------
# Координаты городов для блока «Рядом». Колонка «Координаты» в таблице, если заполнена, важнее.
CITY_LL = {
    'Москва': (55.76, 37.62), 'Санкт-Петербург': (59.94, 30.31), 'Новосибирск': (55.03, 82.92), 'Тольятти': (53.51, 49.42),
    'Тюмень': (57.15, 65.53), 'Саратов': (51.53, 46.03), 'Екатеринбург': (56.84, 60.61), 'Волгоград': (48.71, 44.51),
    'Пермь': (58.01, 56.23), 'Брянск': (53.24, 34.36), 'Старый Оскол': (51.30, 37.84), 'Оренбург': (51.77, 55.10),
    'Нижний Новгород': (56.33, 44.00), 'Владимир': (56.13, 40.41), 'Тверь': (56.86, 35.90), 'Чебоксары': (56.15, 47.25),
    'Владикавказ': (43.02, 44.68), 'Калининград': (54.71, 20.51), 'Чита': (52.03, 113.50), 'Рязань': (54.63, 39.74),
    'Пушкино': (56.01, 37.85), 'Кемерово': (55.35, 86.09), 'Волжский': (48.79, 44.78), 'Барнаул': (53.35, 83.78),
    'Томск': (56.48, 84.95), 'Ростов-на-Дону': (47.24, 39.71), 'Вологда': (59.22, 39.89), 'Евпатория': (45.19, 33.37),
    'Челябинск': (55.16, 61.40), 'Красногорск': (55.83, 37.33), 'Арамиль': (56.70, 60.83), 'Курск': (51.73, 36.19),
    'Владивосток': (43.12, 131.89), 'Омск': (54.99, 73.37), 'Первоуральск': (56.91, 59.94), 'Удомля': (57.88, 35.01),
    'Липецк': (52.61, 39.59), 'Шахты': (47.71, 40.21), 'Клин': (56.33, 36.73), 'Озерск': (55.76, 60.71),
    'Качканар': (58.70, 59.48), 'Казань': (55.79, 49.12), 'Реутов': (55.76, 37.86), 'Великий Устюг': (60.76, 46.30),
    'Оленевка': (45.38, 32.53), 'Якутск': (62.03, 129.73), 'Смоленск': (54.78, 32.05), 'Самусь': (56.75, 84.72),
    'Малоярославец': (55.01, 36.46), 'Пионерский': (54.95, 20.22), 'Калуга': (54.51, 36.26), 'Киров': (58.60, 49.66),
    'Сыктывкар': (61.67, 50.84), 'Сельцо': (53.37, 34.10), 'Ярославль': (57.63, 39.87), 'Октябрьский': (54.48, 53.47),
    'Пенза': (53.20, 45.00), 'Новошахтинск': (47.76, 39.93), 'Севастополь': (44.62, 33.53), 'Хабаровск': (48.48, 135.08),
    'Нижневартовск': (60.94, 76.57), 'Краснодар': (45.04, 38.98), 'Уссурийск': (43.80, 131.95), 'Железногорск': (52.34, 35.35),
    'Выборг': (60.71, 28.75), 'Луганск': (48.57, 39.33), 'Полярные Зори': (67.37, 32.50), 'Орск': (51.23, 58.47),
    'Мончегорск': (67.94, 32.93), 'Татарский Дюм-Дюм': (55.85, 51.56), 'Заречный': (53.20, 45.17), 'Советский': (61.36, 63.58),
    'Солнечногорск': (56.18, 36.98), 'Березники': (59.41, 56.82), 'Люберцы': (55.68, 37.89), 'Магнитогорск': (53.41, 58.98),
    'Вельск': (61.07, 42.10), 'Тамбов': (52.72, 41.45), 'Феодосия': (45.03, 35.38), 'Всеволожск': (60.02, 30.65),
    'Остров Русский': (43.03, 131.89), 'Красноярск': (56.01, 92.85), 'Уфа': (54.74, 55.97), 'Самара': (53.20, 50.15),
    'Гурьевск': (54.77, 20.60), 'Иркутск': (52.29, 104.28), 'Новый Уренгой': (66.08, 76.68), 'Каменск-Уральский': (56.41, 61.93),
    'Ижевск': (56.85, 53.20), 'Сочи': (43.60, 39.73), 'Воронеж': (51.66, 39.20), 'Белгород': (50.60, 36.59),
    'Курган': (55.44, 65.34), 'Сургут': (61.25, 73.40), 'Ульяновск': (54.32, 48.40), 'Тула': (54.19, 37.62),
    'Иваново': (57.00, 40.97), 'Кострома': (57.77, 40.93), 'Мурманск': (68.97, 33.07), 'Архангельск': (64.54, 40.54),
    'Петрозаводск': (61.79, 34.36), 'Набережные Челны': (55.74, 52.40), 'Астрахань': (46.35, 48.04), 'Ставрополь': (45.04, 41.97),
    'Махачкала': (42.98, 47.50), 'Новокузнецк': (53.76, 87.12), 'Абакан': (53.72, 91.44), 'Улан-Удэ': (51.83, 107.58),
    'Симферополь': (44.95, 34.10), 'Йошкар-Ола': (56.63, 47.89), 'Саранск': (54.19, 45.18), 'Псков': (57.82, 28.33),
    'Великий Новгород': (58.52, 31.27), 'Орёл': (52.97, 36.06), 'Ханты-Мансийск': (61.00, 69.02), 'Благовещенск': (50.27, 127.53),
    'Южно-Сахалинск': (46.96, 142.73), 'Петропавловск-Камчатский': (53.02, 158.65), 'Стерлитамак': (53.63, 55.95),
}
MONTHS_PREP = ['январе', 'феврале', 'марте', 'апреле', 'мае', 'июне', 'июле', 'августе', 'сентябре', 'октябре', 'ноябре', 'декабре']
NEAR_KM = 450


def parse_ll(s):
    m = re.match(r'\s*(-?\d+(?:[.,]\d+)?)\s*[,;\s]\s*(-?\d+(?:[.,]\d+)?)', s or '')
    return (float(m.group(1).replace(',', '.')), float(m.group(2).replace(',', '.'))) if m else None


def city_ll(c, evs):
    for e in evs:
        if e.get('ll'):
            return e['ll']
    return CITY_LL.get(c)


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def series_key(t):
    t = re.sub(r"[«»\"“”]", '', t.lower().replace('ё', 'е'))
    t = re.sub(r"\b(?:19|20)\d\d\b|'\d\d\b|\b\d{1,2}\.\d{1,2}\b", ' ', t)
    t = re.sub(r'[^a-zа-я0-9]+', ' ', t)
    return ' '.join(t.split())


def series_name(t):
    t = re.sub(r"\s*(?:\b(?:19|20)\d\d\b|'\d\d\b)\s*", ' ', t)
    return re.sub(r'\s{2,}', ' ', t).strip(' -–—|·')


def join_ru(xs):
    return xs[0] if len(xs) == 1 else ', '.join(xs[:-1]) + ' и ' + xs[-1]


CITY_PREP = {
    'Москва': 'Москве', 'Нижний Новгород': 'Нижнем Новгороде', 'Ростов-на-Дону': 'Ростове-на-Дону', 'Великий Новгород': 'Великом Новгороде',
    'Набережные Челны': 'Набережных Челнах', 'Чебоксары': 'Чебоксарах', 'Ярославль': 'Ярославле', 'Ставрополь': 'Ставрополе',
    'Севастополь': 'Севастополе', 'Симферополь': 'Симферополе', 'Тольятти': 'Тольятти', 'Сочи': 'Сочи', 'Иваново': 'Иванове',
    'Кемерово': 'Кемерове', 'Пушкино': 'Пушкино', 'Одинцово': 'Одинцове', 'Старый Оскол': 'Старом Осколе', 'Нижний Тагил': 'Нижнем Тагиле',
    'Каменск-Уральский': 'Каменске-Уральском', 'Комсомольск-на-Амуре': 'Комсомольске-на-Амуре', 'Южно-Сахалинск': 'Южно-Сахалинске',
    'Петропавловск-Камчатский': 'Петропавловске-Камчатском', 'Усть-Мая': 'Усть-Мае', 'Алматы': 'Алматы', 'Ереван': 'Ереване',
    'Санкт-Петербург': 'Санкт-Петербурге', 'Тверь': 'Твери', 'Абу-Даби': 'Абу-Даби', 'Душанбе': 'Душанбе', 'Великий Устюг': 'Великом Устюге',
    'Шахты': 'Шахтах', 'Сельцо': 'Сельце', 'Евпатория': 'Евпатории', 'Удомля': 'Удомле', 'Самусь': 'Самуси', 'Оленевка': 'Оленевке',
    'Малоярославец': 'Малоярославце', 'Пионерский': 'Пионерском', 'Волжский': 'Волжском', 'Арамиль': 'Арамили',
}
CITY_PREP_FEM = ('Пермь', 'Казань', 'Тюмень', 'Рязань', 'Астрахань', 'Сызрань', 'Кострома', 'Обь', 'Керчь')


def city_prep(c):
    """«в Екатеринбурге»: предложный падеж для заголовка. Не уверены — None (тогда «— Город»)."""
    if c in CITY_PREP:
        return CITY_PREP[c]
    if ' ' in c or '-' in c or not re.match(r'^[А-ЯЁ][а-яё]+$', c):
        return None
    if c in CITY_PREP_FEM and c.endswith('ь'):
        return c[:-1] + 'и'
    if re.search(r'[бвгджзклмнпрстфхцчшщ]$', c):
        return c + 'е'
    if c.endswith('ий'):
        return c[:-2] + 'ом'
    if c.endswith('й'):
        return c[:-1] + 'е'
    if re.search(r'[^кгхжчшщц]а$', c):
        return c[:-1] + 'е'
    if re.search(r'[кгх]а$', c):
        return c[:-1] + 'е'
    if c.endswith('я'):
        return c[:-1] + 'и' if c.endswith('ия') else c[:-1] + 'е'
    return None


def city_h1(c):
    p = city_prep(c)
    return ('Соревнования по кроссфиту в %s' % p) if p else ('Соревнования по кроссфиту — %s' % c)


def city_orgs(c, l):
    """Блок «Кто проводит турниры в городе»: организаторы со страницами на Полигоне."""
    seen = {}
    for e in l:
        k = org_id(e)
        if k in ORG_PAGES and e['city_short'] == c:
            seen.setdefault(k, 0)
            seen[k] += 1
    if not seen:
        return ''
    p = city_prep(c)
    items = []
    for k, n in sorted(seen.items(), key=lambda x: (-x[1], ORG_PAGES[x[0]]['name']))[:12]:
        o = ORG_PAGES[k]
        logo = ('<img src="%s" alt="" width="40" height="40" loading="lazy">' % E(gimg(o['logo'], 80, 80))) if o.get('logo') else '<span class="ol0">%s</span>' % E(o['name'][:1].upper())
        items.append('<a href="/org/%s/">%s<b>%s</b><small>%d %s здесь</small></a>' % (o['slug'], logo, E(o['name']), n, plural(n, 'турнир', 'турнира', 'турниров')))
    return '<section><h2>Кто проводит турниры %s</h2><div class="cityorgs">%s</div></section>' % (E('в ' + p) if p else '— ' + E(c), ''.join(items))


def city_lead(c, l):
    """Абзац для страницы города — считается из таблицы при каждой сборке."""
    up = sorted([e for e in l if not e['past']], key=lambda e: e['start'])
    past = [e for e in l if e['past']]
    out = []
    if up:
        e = up[0]
        n_open = sum(1 for x in up if status(x)[1] != 'Регистрация закрыта')
        s = 'Ближайший старт в городе %s — %s, «%s».' % (c, frange(e['start'], e['end']), e['title'])
        if len(up) > 1:
            s += ' Всего впереди %d %s' % (len(up), plural(len(up), 'турнир', 'турнира', 'турниров'))
            s += (', у %d открыта регистрация.' % n_open) if n_open else '.'
        out.append(s)
    if past:
        y0 = min(e['start'].year for e in past)
        by_sp = defaultdict(int)
        for e in past:
            by_sp[e['sport']] += 1
        sp = ['%d по %s' % (n, SPORTS[k][2]) for k, n in sorted(by_sp.items(), key=lambda x: -x[1]) if k in SPORTS][:3]
        s = 'С %d года здесь %s %d %s' % (y0, plural(len(past), 'прошёл', 'прошло', 'прошло'), len(past), plural(len(past), 'турнир', 'турнира', 'турниров'))
        s += (': ' + join_ru(sp) + '.') if len(sp) > 1 else '.'
        out.append(s)
    months = defaultdict(int)
    for e in past:
        months[e['start'].month] += 1
    top = [m for m, n in sorted(months.items(), key=lambda x: (-x[1], x[0])) if n >= 2][:3]
    if len(past) >= 3 and top:
        out.append('Чаще всего старты здесь бывают в %s.' % join_ru([MONTHS_PREP[m - 1] for m in sorted(top)]))
    ser = defaultdict(list)
    for e in l:
        ser[series_key(e['title'])].append(e)
    reg = []
    for k, xs in ser.items():
        if k and len(set(x['start'].year for x in xs)) >= 2:
            last = max(xs, key=lambda x: x['start'])
            reg.append((last['start'].month, series_name(last['title']) + ' (' + MONTHS_NOM[last['start'].month - 1].lower() + ')'))
    if reg:
        out.append('Регулярные турниры: %s.' % join_ru([x[1] for x in sorted(reg)][:3]))
    if not up:
        nxt = ''
        if len(past) >= 3 and months:
            cand = sorted(months) if months else []
            later = [m for m in cand if m > TODAY.month] or cand
            if later:
                nxt = ' По прошлым сезонам следующий старт стоит ждать в %s.' % MONTHS_PREP[later[0] - 1]
        out.append('Новых анонсов пока нет.' + nxt + ' Подпишитесь на город в боте — пришлём анонс, как только он появится.')
    if not out:
        out.append('Турниры по кроссфиту, функциональному многоборью и ГТО в городе %s — даты, уровни, взносы и регистрация.' % c)
    return ' '.join(out)


def city_near(c, l, ru):
    """Ближайшие предстоящие турниры в соседних городах (до NEAR_KM км) — когда в самом городе пусто."""
    if any(not e['past'] for e in l):
        return ''
    me = city_ll(c, l)
    if not me:
        return ''
    near = []
    for e in ru:
        if e['past'] or e['online'] or e['city_short'] == c:
            continue
        ll = e.get('ll') or CITY_LL.get(e['city_short'])
        if ll and km(me, ll) <= NEAR_KM:
            near.append(e)
    near.sort(key=lambda e: e['start'])
    if not near:
        return ''
    return '<section><h2>Рядом · %d</h2>%s</section>' % (min(len(near), 5), list_html(near[:5], False))


def build(events):
    # промо: не больше PROMO_MAX одновременно — ближайшие по дате, остальные ждут очереди
    for i, x in enumerate(sorted([x for x in events if x.get('promo')], key=lambda x: x['start'])):
        if i >= PROMO_MAX:
            x['promo'] = False
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, 'assets'))
    with open(os.path.join(OUT, 'assets', 'style.css'), 'w', encoding='utf-8') as f:
        f.write(CSS.strip())
    urls = []

    ru = [e for e in events if not e['abroad']]
    by_city = defaultdict(list)
    for e in ru:
        if not e['online'] and e['city'] != 'Город уточняется':
            by_city[e['city_short']].append(e)
    city_pages = {slug(c): c for c, l in by_city.items() if len(l) >= 2 or any(not x['past'] for x in l)}
    MENU[0] = catalog_menu(events, city_pages, by_city)
    cities_index(events, city_pages, by_city)
    urls.append(('/goroda/', 'daily', '0.6'))

    ORG_PAGES.clear()
    load_logos()
    load_lbs()
    _STORIES.clear()
    collect_orgs(events)
    LBMAP.clear()
    for e in events:
        if lb_for(e) and not e['past']:
            LBMAP[e['id']] = {'lb': lb_for(e), 'reg': lb_reg(e)}
        event_page(e, city_pages, events)
        urls.append((ev_url(e), 'weekly' if not e['past'] else 'yearly', '0.8' if not e['past'] else '0.4'))

    for s, c in city_pages.items():
        l = by_city[c]
        n = sum(1 for e in l if not e['past'])
        cp = city_prep(c)
        listing('/goroda/%s/' % s, city_h1(c),
                city_lead(c, l), l,
                ('Соревнования по кроссфиту и функциональному многоборью в %s — %s | %s' % (cp, season(), BRAND)) if cp else
                'Соревнования по кроссфиту и функциональному многоборью — %s, %s | %s' % (c, season(), BRAND),
                'Календарь турниров по кроссфиту, функциональному многоборью и ГТО: %s. Даты, уровни, взносы, ссылки на регистрацию.' % c,
                '<p><a class="btn ghost" data-goal="city_sub" href="https://t.me/%s?start=c_%s" target="_blank" rel="noopener">'
                '🔔 Новые турниры в городе %s — в Telegram</a></p>' % (BOT, s[:60], E(c)) + city_near(c, l, ru), after=city_orgs(c, l))
        urls.append(('/goroda/%s/' % s, 'daily', '0.7'))

    for lv, (s, h1, lead) in LEVELS.items():
        l = [e for e in ru if lv in e['levels']]
        listing('/uroven/%s/' % s, h1, lead + ' Предстоящие турниры в России — со ссылками на регистрацию.', l,
                '%s по кроссфиту и функциональному многоборью, %s | %s' % (h1, season(), BRAND),
                '%s: кроссфит, функциональное многоборье, ГТО. Даты, города, взносы и регистрация.' % h1)
        urls.append(('/uroven/%s/' % s, 'daily', '0.7'))

    for sp, (s, h1, gen) in SPORTS.items():
        l = [e for e in ru if e['sport'] == sp]
        listing('/vid/%s/' % s, 'Соревнования по %s' % gen, 'Календарь турниров по %s в России: даты, города, уровни, взносы и регистрация.' % gen, l,
                'Соревнования по %s %s — календарь турниров | %s' % (gen, season(), BRAND),
                'Все предстоящие турниры по %s в России и СНГ: даты, города, уровни и ссылки на регистрацию.' % gen)
        urls.append(('/vid/%s/' % s, 'daily', '0.7'))

    for o in ORG_PAGES.values():
        urls.append((org_page(o), 'weekly', '0.5'))
    orgs_index()
    if ORG_PAGES:
        urls.append(('/org/', 'weekly', '0.4'))

    ab = [e for e in events if e['abroad']]
    listing('/za-rubezhom/', 'Турниры за рубежом', 'Соревнования по кроссфиту и фитнес-гонкам в странах, куда просто доехать: ОАЭ, Турция, Израиль, Египет, Казахстан, Таиланд и другие.', ab,
            'Турниры по кроссфиту за рубежом — %s | %s' % (season(), BRAND), 'Зарубежные турниры по кроссфиту и фитнес-гонкам: даты, города, взносы, регистрация.')
    urls.append(('/za-rubezhom/', 'daily', '0.6'))

    past = sorted([e for e in events if e['past']], key=lambda e: e['start'], reverse=True)
    body = '<div class="crumbs"><a href="/">Все турниры</a></div><h1>Архив турниров</h1><p class="lead">Все прошедшие соревнования из календаря «Полигона» — %d %s. Только турниры с протоколами — на странице <a href="/rezultaty/">«Результаты»</a>.</p>%s' % (
        len(past), plural(len(past), 'турнир', 'турнира', 'турниров'), list_html(past, False))
    nres = results_page(events)
    if nres:
        urls.append(('/rezultaty/', 'weekly', '0.5'))
    itogi_year = TODAY.year if TODAY.month >= 11 else TODAY.year - 1
    if itogi_page(events, itogi_year):
        urls.append(('/itogi-%d/' % itogi_year, 'weekly', '0.5'))
    write('/arhiv/', page('/arhiv/', 'Архив турниров по кроссфиту и функциональному многоборью | ' + BRAND, 'Прошедшие соревнования по кроссфиту, ФМ и ГТО из календаря «Полигона».', body))
    urls.append(('/arhiv/', 'weekly', '0.3'))

    # главная
    up = [e for e in events if not e['past'] and not e['abroad']]
    cities = sorted(((c, sum(1 for e in by_city[c] if not e['past'])) for c in city_pages.values()), key=lambda x: (-x[1], x[0]))
    chips = lambda items: '<div class="chips">%s</div>' % ''.join('<a href="%s">%s<span>%s</span></a>' % (h, E(t), n) for h, t, n in items)
    extra = ('<h2 style="margin-top:28px">Города</h2>' + chips([('/goroda/%s/' % slug(c), c, n) for c, n in cities if n] or [('/arhiv/', 'Архив', len(past))]) +
             '<h2 style="margin-top:28px">Уровень</h2>' + chips([('/uroven/%s/' % s, {'Дети и подростки': 'Дети'}.get(lv, lv), sum(1 for e in up if lv in e['levels'])) for lv, (s, h, _) in LEVELS.items()]) +
             '<h2 style="margin-top:28px">Вид спорта</h2>' + chips([('/vid/%s/' % s, h, sum(1 for e in up if e['sport'] == sp)) for sp, (s, h, _) in SPORTS.items()] + [('/za-rubezhom/', 'За рубежом', sum(1 for e in ab if not e['past']))]) +
             ('<h2 style="margin-top:28px">Прошедшие</h2>' + chips([('/rezultaty/', 'Результаты', sum(1 for e in events if e['past'] and e.get('res'))), ('/arhiv/', 'Архив', len(past)), ('/org/', 'Организаторы', len(ORG_PAGES)),
                                                         ('/itogi-%d/' % (TODAY.year if TODAY.month >= 11 else TODAY.year - 1), 'Итоги %d' % (TODAY.year if TODAY.month >= 11 else TODAY.year - 1), sum(1 for e in events if e['start'].year == (TODAY.year if TODAY.month >= 11 else TODAY.year - 1)))])))
    # «Скоро закрывается регистрация»: дедлайн в ближайшие 7 дней
    def row_dl(x):
        n = (x['deadline'] - TODAY).days
        lab = 'последний день' if n == 0 else ('остался 1 день' if n == 1 else 'осталось %d %s' % (n, plural(n, 'день', 'дня', 'дней')))
        return re.sub(r'<span class="st [^"]*">[^<]*</span></li>$', '<span class="st hot">%s</span></li>' % E('рег. — ' + lab), row_img(x))
    soon = sorted([x for x in events if not x['past'] and x['deadline'] and 0 <= (x['deadline'] - TODAY).days <= 7], key=lambda x: (x['deadline'], x['start']))
    promos = [x for x in events if x.get('promo')]
    promo_html = ('<section class="promo-sec"><div class="ph2"><h2>Рекомендуем</h2><span class="note">Турниры, которые организаторы попросили выделить</span></div>'
                  '<div class="pgrid">%s</div></section>' % ''.join(promo_card(x) for x in promos)) if promos else ''
    soon_html = promo_html + ('<section class="soon"><h2>Скоро закрывается регистрация</h2>%s</section>' % list_html(soon, False, row_dl)) if soon else ''
    body = ('<h1>Календарь соревнований по кроссфиту, функциональному многоборью и ГТО</h1>'
            '<p class="lead">%d %s впереди в %d %s России и СНГ. Новички, любители, RX, мастера и дети — выбирайте старт по уровню и городу. '
            'Есть и <a href="%s">интерактивный календарь с фильтрами и картой</a>.</p>%s%s<section><h2>Ближайшие турниры</h2>%s</section>%s') % (
        len(up), plural(len(up), 'турнир', 'турнира', 'турниров'), len([c for c, n in cities if n]), plural(len([c for c, n in cities if n]), 'городе', 'городах', 'городах'),
        MAIN, soon_html, extra, list_html(up), cta())
    site_ld = {'@context': 'https://schema.org', '@type': 'WebSite', 'name': BRAND, 'url': SITE + '/', 'inLanguage': 'ru'}
    write(CAT, page(CAT, 'Календарь соревнований по кроссфиту, функциональному многоборью и ГТО %s | %s' % (season(), BRAND),
                    'Все предстоящие турниры по кроссфиту, функциональному многоборью и ГТО в России и СНГ: даты, города, уровни и регистрация.', body,
                    og_card('/og/index.png', 'Кроссфит · функциональное многоборье · ГТО', 'Календарь соревнований в России и СНГ',
                            '%d %s впереди' % (len(up), plural(len(up), 'турнир', 'турнира', 'турниров'))), [site_ld]))
    urls.insert(0, (CAT, 'daily', '1.0'))

    # поиск: индекс турниров и организаторов для страницы /poisk/ и формы в шапке
    idx = [{'k': 'o', 't': o['name'], 'u': '/org/%s/' % o['slug'], 'n': len(o['events']),
            'c': ', '.join(sorted({e['city_short'] for e in o['events'] if not e['online'] and e['city'] != 'Город уточняется'})[:4])} for o in ORG_PAGES.values()]
    idx += [{'k': 'e', 't': e['title'], 'u': ev_url(e), 'd': frange(e['start'], e['end']), 's': e['start'].isoformat(), 'c': e['city'],
             'o': e.get('org') or '', 'x': ' '.join([e['sport']] + list(e['levels']) + list(e['format'])), 'p': 1 if e['past'] else 0} for e in events]
    write('/search.json', json.dumps(idx, ensure_ascii=False, separators=(',', ':')))
    write('/poisk/', page('/poisk/', 'Поиск турниров и организаторов | ' + BRAND,
                          'Поиск по турнирам и организаторам календаря «Полигон»: название, город, клуб.', SEARCH_BODY, noindex=True))

    write('/404.html', page('/404.html', 'Страница не найдена | ' + BRAND, 'Страница не найдена',
                            '<h1>Страница не найдена</h1><p class="lead">Возможно, турнир удалили или переименовали. <a href="/">Все турниры</a> · <a href="%s">Календарь</a></p>' % MAIN, noindex=True))
    if tilda_pages():
        urls[0:0] = [('/', 'daily', '1.0'), ('/organizers', 'monthly', '0.6'), ('/pro/', 'monthly', '0.6')]
    sm = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    sm += ['<url><loc>%s</loc><lastmod>%s</lastmod><changefreq>%s</changefreq><priority>%s</priority></url>' % (E(SITE + u), TODAY.isoformat(), f, p) for u, f, p in urls]
    sm.append('</urlset>')
    write('/sitemap.xml', '\n'.join(sm))
    write('/robots.txt', ('User-agent: *\nDisallow: /\n' if NOINDEX else 'User-agent: *\nAllow: /\nDisallow: /_preview/\nSitemap: %s/sitemap.xml\n' % SITE))
    host = urlparse(SITE).netloc
    if host and not host.endswith('github.io'):
        write('/CNAME', host + '\n')
    return len(urls)


if __name__ == '__main__':
    RAW_CSV = load_csv(sys.argv)
    evs = parse(RAW_CSV)
    n = build(evs)
    print('Турниров: %d (предстоящих %d), страниц: %d → %s/' % (len(evs), sum(1 for e in evs if not e['past']), n, OUT))
