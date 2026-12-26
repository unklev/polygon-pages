#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Мост хронометража → лидерборд Полигона (thepolygon.ru/lb).

Берёт отметки чипов («номер, точка, время») из программы хронометража или ридера
и каждые несколько секунд отправляет их в лидерборд. Отрезки и итог гонки
считаются в лидерборде сами, зрители видят их почти сразу.

Нужно: Python 3.8+ (больше ничего ставить не надо), ID турнира и ключ хронометража
(Панель организатора → «Судьи» → «Отметки на дистанции» → «Показать ключ хронометража»).

ОТКУДА БРАТЬ ОТМЕТКИ
  --file отметки.csv   программа хронометража дописывает строки в файл (CSV/TXT) — мост читает новые строки
  --tcp 192.168.1.50:10000   ридер или программа отдаёт строки по сети (TCP) — мост подключается и читает
  --stdin              строки со стандартного ввода

ФОРМАТ СТРОКИ
  Столбцы через запятую, точку с запятой или табуляцию. По умолчанию: номер, точка, время.
  Другой порядок — --cols, например --cols time,bib или --cols chip,point,time.
  Если первая строка файла — заголовок (Bib / Номер, Point / Точка, Time / Время), столбцы найдутся сами.
    номер  — стартовый номер участника (или chip — номер чипа, тогда нужен --chips)
    точка  — 0 или start/старт — старт, 1..N — конец отрезка, N или finish/финиш — финиш.
             Свои названия точек — --points "start=0,ROX1=1,SKI=2,finish=16".
             Нет столбца точки (--cols bib,time или --loop) — режим петли: один коврик на каждом круге,
             каждое прохождение — следующая точка, повторные чтения в пределах --gap секунд отбрасываются.
    время  — 10:15:32.45 (время суток, дата — сегодня или --date), 2026-12-26 10:15:32,
             Unix-время в секундах или миллисекундах.

ПРИМЕРЫ
  python3 chip-bridge.py --id my-race --key 35e0...330 --file passings.csv
  python3 chip-bridge.py --id my-race --key 35e0...330 --tcp 192.168.1.50:3601 --cols chip,time --chips chips.csv --loop
  (ключ можно не писать в команде: set LB_TKEY=... в Windows, export LB_TKEY=... в macOS/Linux)

Без интернета отметки копятся в файле очереди (bridge-queue.json рядом с мостом) и уходят, когда связь вернётся.
Повторная отправка безопасна: лидерборд оставляет первую отметку точки.
Ctrl+C — остановить.
"""
import argparse, datetime as dt, io, json, os, re, socket, sys, threading, time, urllib.request

URL = 'https://script.google.com/macros/s/AKfycbyGgRhjg6cIgroXVK4XWciZ-jAIpkbPZv9iB4nMYm0eYRG1O1Jdfd63bM8dzRZuonLYrQ/exec'
HEAD = {'bib': r'^(bib|№|номер|ст\.? ?номер|стартовый номер|start ?no|nr)$', 'chip': r'^(chip|чип|tag|transponder|epc)$',
        'point': r'^(point|точка|split|location|loop|antenna|timing ?point|отсечка)$', 'time': r'^(time|время|timestamp|t)$'}

def log(*a):
    print(dt.datetime.now().strftime('%H:%M:%S'), *a, flush=True)

def parse_time(s, day, offset):
    s = s.strip().replace(',', '.')
    if not s:
        return None
    if re.fullmatch(r'\d{12,14}(\.\d+)?', s):          # миллисекунды
        return int(float(s)) + int(offset * 1000)
    if re.fullmatch(r'\d{9,11}(\.\d+)?', s):           # секунды
        return int(float(s) * 1000) + int(offset * 1000)
    m = re.fullmatch(r'(?:(\d{4}-\d{2}-\d{2})[ T])?(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?', s)
    if not m:
        return None
    d = dt.date.fromisoformat(m.group(1)) if m.group(1) else day
    frac = float('0.' + m.group(5)) if m.group(5) else 0.0
    t = dt.datetime(d.year, d.month, d.day, int(m.group(2)), int(m.group(3)), int(m.group(4)))
    return int((time.mktime(t.timetuple()) + frac + offset) * 1000)

class Bridge:
    def __init__(self, a):
        self.a = a
        self.cols = [c.strip().lower() for c in a.cols.split(',')]
        self.points = {}
        for kv in filter(None, (x.strip() for x in (a.points or '').split(','))):
            k, _, v = kv.partition('=')
            self.points[k.strip().lower()] = int(v)
        self.chips = {}
        if a.chips:
            with open(a.chips, encoding='utf-8-sig') as f:
                for line in f:
                    p = re.split(r'[,;\t]', line.strip())
                    if len(p) >= 2 and p[0] and p[1]:
                        self.chips[p[0].strip()] = p[1].strip()
            log('чипов в таблице:', len(self.chips))
        self.qfile = a.queue
        self.q = []
        if os.path.exists(self.qfile):
            try:
                self.q = json.load(open(self.qfile, encoding='utf-8'))
                log('в очереди с прошлого раза:', len(self.q))
            except Exception:
                self.q = []
        self.lock = threading.Lock()
        self.sent = 0

    def header(self, parts):
        low = [p.strip().lower() for p in parts]
        found = {}
        for i, h in enumerate(low):
            for k, rx in HEAD.items():
                if k not in found and re.match(rx, h):
                    found[k] = i
        if 'time' in found and ('bib' in found or 'chip' in found):
            self.cols = [''] * len(low)
            for k, i in found.items():
                self.cols[i] = k
            log('столбцы из заголовка:', ', '.join(c or '—' for c in self.cols))
            return True
        return False

    def line(self, raw):
        raw = raw.strip().lstrip('\ufeff')
        if not raw or raw.startswith('#'):
            return
        parts = raw.split('\t') if '\t' in raw else raw.split(';') if ';' in raw else raw.split(',')
        parts = [p.strip().strip('"') for p in parts]
        if not any(re.search(r'\d', p) for p in parts if p) or self.header(parts):
            return
        rec = {c: parts[i] for i, c in enumerate(self.cols) if c and i < len(parts)}
        bib = rec.get('bib') or self.chips.get(rec.get('chip', ''), '')
        if not bib:
            log('пропуск: нет номера', raw); return
        ts = parse_time(rec.get('time', ''), self.a.day, self.a.offset)
        if ts is None:
            log('пропуск: не понял время', raw); return
        it = {'bib': bib, 'ts': ts}
        pt = rec.get('point', '').strip()
        if pt and not self.a.loop:
            k = pt.lower()
            if k in self.points:
                it['p'] = self.points[k]
            elif re.fullmatch(r'\d+', k):
                it['p'] = int(k)
            elif k in ('start', 'старт', 'finish', 'финиш'):
                it['p'] = k
            else:
                log('пропуск: неизвестная точка «%s» — добавьте её в --points' % pt, raw); return
        with self.lock:
            self.q.append(it)
            self.save()

    def save(self):
        try:
            json.dump(self.q, open(self.qfile, 'w', encoding='utf-8'))
        except Exception as e:
            log('не получилось сохранить очередь:', e)

    def post(self, body):
        req = urllib.request.Request(self.a.url, data=json.dumps(body).encode('utf-8'), method='POST',
                                     headers={'Content-Type': 'text/plain;charset=utf-8'})
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode('utf-8'))

    def sender(self):
        while True:
            time.sleep(self.a.every)
            with self.lock:
                batch = self.q[:500]
            if not batch:
                continue
            try:
                r = self.post({'action': 'lb_split', 'id': self.a.id, 'key': self.a.key, 'items': batch, 'gap': self.a.gap})
            except Exception as e:
                log('нет связи (%s) — в очереди %d, повторю' % (e.__class__.__name__, len(self.q)))
                continue
            if r.get('error') == 'busy':
                continue
            if r.get('error'):
                msg = {'bad_key': 'неверный ключ хронометража (выдали новый?)', 'frozen': 'результаты заморожены организатором',
                       'not_found': 'нет турнира с таким ID', 'no_race': 'в турнире нет фитнес-гонки'}.get(r['error'], r['error'])
                log('лидерборд не принял отметки:', msg)
                if r['error'] in ('bad_key', 'not_found'):
                    os._exit(2)
                continue
            with self.lock:
                del self.q[:len(batch)]
                self.save()
            self.sent += r.get('applied', 0)
            log('отправлено %d, новых %d, повторов %d, всего принято %d%s' % (len(batch), r.get('applied', 0), r.get('same', 0), self.sent,
                ', в очереди ' + str(len(self.q)) if self.q else ''))
            for b in r.get('bad', []):
                why = {'no_athlete': 'нет участника с таким номером', 'no_race': 'участник не в гонке', 'bad_time': 'странное время',
                       'bad_point': 'нет такой точки', 'order': 'отметка раньше предыдущей'}.get(b.get('e'), b.get('e'))
                log('  не принято: №%s — %s' % (b.get('bib', '?'), why))

def follow_file(br, path):
    pos = 0
    pending = ''
    log('читаю файл', path)
    while True:
        try:
            size = os.path.getsize(path)
            if size < pos:
                pos = 0                     # файл начали заново
            if size > pos:
                with open(path, 'rb') as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
                try:
                    text = chunk.decode('utf-8-sig')
                except UnicodeDecodeError:
                    text = chunk.decode('cp1251')
                text = pending + text
                lines = text.split('\n')
                pending = lines.pop()
                for ln in lines:
                    br.line(ln)
        except FileNotFoundError:
            pass
        time.sleep(0.5)

def follow_tcp(br, addr):
    host, _, port = addr.rpartition(':')
    while True:
        try:
            log('подключаюсь к', addr)
            with socket.create_connection((host, int(port)), timeout=10) as s:
                s.settimeout(None)
                log('подключено')
                buf = b''
                while True:
                    data = s.recv(4096)
                    if not data:
                        break
                    buf += data
                    *lines, buf = buf.split(b'\n')
                    for ln in lines:
                        br.line(ln.decode('utf-8', 'replace').replace('\r', ''))
            log('соединение закрыто')
        except Exception as e:
            log('нет соединения с ридером (%s), повторю через 5 с' % e.__class__.__name__)
        time.sleep(5)

def main():
    p = argparse.ArgumentParser(description='Мост хронометража → лидерборд Полигона')
    p.add_argument('--id', required=True, help='ID турнира (из адреса лидерборда)')
    p.add_argument('--key', default=os.environ.get('LB_TKEY', ''), help='ключ хронометража (или переменная LB_TKEY)')
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument('--file'); src.add_argument('--tcp'); src.add_argument('--stdin', action='store_true')
    p.add_argument('--cols', default='bib,point,time', help='порядок столбцов: bib|chip, point, time')
    p.add_argument('--points', default='', help='свои названия точек: "start=0,ROX1=1,finish=16"')
    p.add_argument('--chips', help='CSV: номер чипа, стартовый номер')
    p.add_argument('--loop', action='store_true', help='точки не указаны: каждое прохождение — следующая точка')
    p.add_argument('--gap', type=float, default=20, help='повторные чтения ближе этого (с) не считаются новым кругом')
    p.add_argument('--date', help='дата для времени суток, по умолчанию сегодня (ГГГГ-ММ-ДД)')
    p.add_argument('--offset', type=float, default=0, help='поправка часов ридера, с (например -1.5)')
    p.add_argument('--every', type=float, default=3, help='как часто отправлять, с')
    p.add_argument('--url', default=URL)
    p.add_argument('--queue', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bridge-queue.json'))
    a = p.parse_args()
    if not a.key:
        p.error('нужен ключ хронометража: --key или переменная LB_TKEY')
    a.day = dt.date.fromisoformat(a.date) if a.date else dt.date.today()
    br = Bridge(a)
    try:
        r = br.post({'action': 'lb_check', 'id': a.id, 'key': a.key})
        if r.get('role') == 'timing':
            log('ключ принят, турнир', a.id)
        elif r.get('role'):
            log('внимание: это ключ не хронометража, а «%s» — лучше взять ключ хронометража' % r['role'])
        else:
            log('лидерборд не принял ключ:', r.get('error')); sys.exit(2)
    except Exception as e:
        log('нет связи с лидербордом (%s) — буду копить отметки и отправлю позже' % e.__class__.__name__)
    threading.Thread(target=br.sender, daemon=True).start()
    try:
        if a.file:
            follow_file(br, a.file)
        elif a.tcp:
            follow_tcp(br, a.tcp)
        else:
            for ln in sys.stdin:
                br.line(ln)
            time.sleep(a.every + 1)
            while br.q:
                time.sleep(1)
    except KeyboardInterrupt:
        log('остановлено; в очереди осталось', len(br.q))

if __name__ == '__main__':
    main()
