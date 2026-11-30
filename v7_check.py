#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyscard>=2.2"]
# ///
"""技術検証 V7
使い方（PowerShell で、このファイルのあるフォルダから）：
  uv run v7_check.py felica          PaSoRiでIDmを読む（Ctrl+C か「q」で終わる）
  uv run v7_check.py felica --demo   PaSoRiなしで、見本のデータで流れを見る
  uv run v7_check.py nfc             NFCタグ用のページを出す（Ctrl+Cで終わる）
  uv run v7_check.py nfc --port 8080 ページの番号（ポート）を変える

初めて nfc を動かすと、Windowsのファイアウォールが許可を聞いてくるので「許可」を押す。
検査PCとスマホは、同じWi-Fiにつなぐ。
"""
import argparse
import csv
import datetime
import html
import re
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSV_PATH = HERE / 'v7_results.csv'
WAIT_SECONDS = 20                    # かざすのを待つ秒数
GET_DATA = [0xFF, 0xCA, 0x00, 0x00, 0x00]   # PC/SCの GET DATA（FeliCaならIDm 8バイトが返る）
PCSC_RID = bytes([0xA0, 0x00, 0x00, 0x03, 0x06])

_csv_lock = threading.Lock()


def now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def write_row(test, device, result, value, note):
    with _csv_lock:
        new_file = not CSV_PATH.exists()
        with open(CSV_PATH, 'a', newline='', encoding='utf-8-sig') as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(['日時', '試験', '端末', '結果', '値', '備考'])
            w.writerow([now(), test, device, result, value, note])


def hexs(data):
    return ' '.join(f'{b:02X}' for b in data)


def card_kind(atr):
    """ATRから、かざしたものの種類を推測する（PC/SC Part 3 の書き方）。"""
    atr = bytes(atr)
    i = atr.find(PCSC_RID)
    if i < 0 or len(atr) < i + 8:
        return '不明（ATRに種類の情報がない）'
    ss, nn = atr[i + 5], atr[i + 6:i + 8]
    if ss == 0x11 or nn == bytes([0x00, 0x3B]):
        return 'FeliCa'
    if ss == 0x03:
        return 'NFC Type A（ISO14443A。FeliCaではない）'
    if ss == 0x07:
        return 'NFC Type B（ISO14443B。FeliCaではない）'
    return f'FeliCaではない（種類コード SS={ss:02X} NN={hexs(nn)}）'


# ---------------------------------------------------------------- FeliCa（PaSoRi）
class PcscReader:
    """PaSoRiをPC/SC（pyscard）で使う。"""

    def __init__(self, index=None):
        try:
            from smartcard.System import readers
        except ImportError:
            raise SystemExit('pyscard が入っていません。「uv run v7_check.py felica」で動かしてください。')
        try:
            found = readers()
        except Exception as e:  
            raise SystemExit(f'カードリーダーの一覧を取れませんでした：{e}\n'
                             'PaSoRiをつなぎ、NFCポートソフトウェアの自己診断が通るか確かめてください。')
        if not found:
            raise SystemExit('カードリーダーが見つかりません。PaSoRiをUSBでつないでから、もう一度実行してください。')
        print('見つかったカードリーダー：')
        for k, r in enumerate(found):
            print(f'  [{k}] {r}')
        if index is None:
            pick = [r for r in found if any(w in str(r).lower() for w in ('sony', 'felica', 'pasori', 'rc-s'))]
            self.reader = pick[0] if pick else found[0]
        else:
            self.reader = found[index]
        print(f'使うリーダー：{self.reader}\n')

    def wait_card(self, seconds):
        """かざされるのを待ち、(ATR, IDm, エラー) を返す。来なければ None。"""
        from smartcard.Exceptions import CardConnectionException, NoCardException
        end = time.time() + seconds
        while time.time() < end:
            conn = self.reader.createConnection()
            try:
                conn.connect()
            except (NoCardException, CardConnectionException):
                time.sleep(0.3)
                continue
            try:
                atr = conn.getATR()
                data, sw1, sw2 = conn.transmit(GET_DATA)
                err = None if (sw1, sw2) == (0x90, 0x00) else f'GET DATA の応答 {sw1:02X} {sw2:02X}'
                return atr, (bytes(data) if err is None else b''), err
            except CardConnectionException as e:
                return [], b'', f'読み取り中に離れた・失敗した：{e}'
            finally:
                try:
                    conn.disconnect()
                except Exception:
                    pass
        return None

    def wait_removed(self, seconds=30):
        from smartcard.Exceptions import CardConnectionException, NoCardException
        end = time.time() + seconds
        while time.time() < end:
            conn = self.reader.createConnection()
            try:
                conn.connect()
                conn.disconnect()
                time.sleep(0.3)
            except (NoCardException, CardConnectionException):
                return


class DemoReader:
    """PaSoRiなしで流れを見るための見本。1台目はFeliCa、2台目はFeliCaではない、3台目はかざさない。"""

    def __init__(self, index=None):
        print('見つかったカードリーダー：\n  [0] 見本のリーダー（PaSoRiなし）\n使うリーダー：見本のリーダー\n')
        self.n = 0

    def wait_card(self, seconds):
        self.n += 1
        time.sleep(0.2)
        if self.n % 3 == 1:
            atr = [0x3B, 0x8F, 0x80, 0x01, 0x80, 0x4F, 0x0C, 0xA0, 0x00, 0x00, 0x03, 0x06, 0x11, 0x00, 0x3B, 0, 0, 0, 0, 0x42]
            return atr, bytes([0x01, 0x2E, 0x4C, 0x5A, 0x8B, 0x3F, 0x10, 0x22]), None
        if self.n % 3 == 2:
            atr = [0x3B, 0x8F, 0x80, 0x01, 0x80, 0x4F, 0x0C, 0xA0, 0x00, 0x00, 0x03, 0x06, 0x03, 0x00, 0x01, 0, 0, 0, 0, 0x6A]
            return atr, bytes([0x04, 0xA2, 0x3B, 0x91]), None
        return None

    def wait_removed(self, seconds=30):
        time.sleep(0.1)


def run_felica(args):
    reader = (DemoReader if args.demo else PcscReader)(args.reader)
    print('端末を1台ずつ PaSoRi にかざしてください。')
    print('Androidは、画面をつけてロックを外し、おサイフケータイ（NFC）をオンにしておく。')
    print(f'端末の名前を入れてEnterを押したら、{WAIT_SECONDS}秒以内にかざす。「q」で終わる。\n')
    try:
        felica_loop(reader)
    except (KeyboardInterrupt, EOFError):
        pass
    print(f'\n結果を {CSV_PATH.name} に足しました。')


def felica_loop(reader):
    total = ok = 0
    while True:
        label = input('端末の名前（例：Pixel 8 検査用1。Enterだけでも可。qで終わる）：').strip()
        if label.lower() == 'q':
            break
        label = label or f'端末{total + 1}'
        print(f'  {WAIT_SECONDS}秒以内にかざしてください…')
        got = reader.wait_card(WAIT_SECONDS)
        total += 1
        if got is None:
            print('  × かざされませんでした（または読めませんでした）\n')
            write_row('FeliCa', label, '読めない', '', f'{WAIT_SECONDS}秒以内に反応がなかった')
            continue
        atr, idm, err = got
        kind = card_kind(atr) if atr else '不明'
        if err:
            print(f'  × 読めませんでした：{err}（種類：{kind}）\n')
            write_row('FeliCa', label, '読めない', '', f'{err}／種類：{kind}／ATR：{hexs(atr)}')
        else:
            is_felica = kind == 'FeliCa' and len(idm) == 8
            ok += is_felica
            mark = '○' if is_felica else '△'
            print(f'  {mark} 読めた：{hexs(idm)}（種類：{kind}、{len(idm)}バイト）')
            write_row('FeliCa', label, 'IDmを読めた' if is_felica else 'FeliCa以外を読んだ', hexs(idm),
                      f'種類：{kind}／ATR：{hexs(atr)}')
            print('  端末を離してください。\n')
            reader.wait_removed()
        print(f'  （ここまで：FeliCaのIDmを読めた端末 {ok} / {total}台）\n')
    return total, ok


# ---------------------------------------------------------------- NFCタグ（検査PCのページ）
def lan_addresses():
    """この検査PCの、Wi-Fiなどでのアドレス。"""
    addrs = []
    try:  # 外へは何も送らない（経路を調べるだけ）
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('192.0.2.1', 80))
        addrs.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in addrs and not ip.startswith('127.'):
                addrs.append(ip)
    except OSError:
        pass
    return addrs or ['127.0.0.1']


def describe_ua(ua):
    """User-Agent から、ざっくり端末の種類を出す（機種名までは分からないことが多い）。"""
    m = re.search(r'iPhone OS (\d+[_\d]*)', ua)
    if m:
        return f'iPhone（iOS {m.group(1).replace("_", ".")}）'
    m = re.search(r'Android ([\d.]+)(?:; ([^;)]+))?', ua)
    if m:
        model = (m.group(2) or '').strip()
        return f'Android {m.group(1)}' + (f'（{model}）' if model and model != 'K' else '')
    return 'その他（PCのブラウザなど）'


PAGE = '''<!doctype html><html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>NFCタグの結果</title></head><body>
<h1>NFCタグを読み取りました</h1>
<p>タグ：{tag}<br>端末：{device}<br>時刻：{time}</p>
<p>検査PCに記録しました。</p>
<form action="/name" method="get">
<input type="hidden" name="id" value="{rid}">
<p>この端末の名前（例：iPhone 13 検査用1）<br><input name="name" size="30"> <button>送る</button></p>
</form></body></html>'''

NAMED = '''<!doctype html><html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>記録しました</title></head><body>
<h1>記録しました</h1><p>{name}</p><p>検査PCの画面に戻ってください。</p></body></html>'''


def make_handler(seen):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *a):  # 毎回のアクセスの記録は出さない
            pass

        def send_page(self, text, code=200):
            body = text.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(url.query)
            ua = self.headers.get('User-Agent', '')
            ip = self.client_address[0]
            if url.path == '/nfc':
                tag = q.get('tag', ['（なし）'])[0]
                device = describe_ua(ua)
                rid = f'{len(seen) + 1}'
                seen[rid] = {'tag': tag, 'device': device, 'ip': ip}
                print(f'[{now()}] NFCタグから開かれた：タグ {tag}／{device}／{ip}')
                write_row('NFCタグ', device, 'ページが開いた', f'タグ {tag}', f'記録番号 {rid}／IP {ip}／{ua}')
                self.send_page(PAGE.format(tag=html.escape(tag), device=html.escape(device),
                                           time=now(), rid=rid))
            elif url.path == '/name':
                rid = q.get('id', [''])[0]
                name = q.get('name', [''])[0].strip()
                rec = seen.get(rid)
                if rec and name:
                    print(f'[{now()}] 記録番号 {rid} の端末名：{name}')
                    write_row('NFCタグ', name, '端末名を記録', f'タグ {rec["tag"]}', f'記録番号 {rid}／{rec["device"]}')
                self.send_page(NAMED.format(name=html.escape(name or '（名前なし）')))
            elif url.path == '/':
                self.send_page('<!doctype html><meta charset="utf-8"><title>V7</title>'
                               '<p>V7 NFCタグの試験ページです。タグには /nfc?tag=1 のURLを書き込みます。</p>')
            else:
                self.send_page('<!doctype html><meta charset="utf-8"><p>ページがありません</p>', 404)
    return Handler


def run_nfc(args):
    seen = {}
    try:
        server = ThreadingHTTPServer(('0.0.0.0', args.port), make_handler(seen))
    except OSError as e:
        raise SystemExit(f'ポート {args.port} を使えません：{e}\n「--port 8080」のように別の番号を指定してください。')
    print('NFCタグ用のページを出しています（Ctrl+Cで終わる）。\n')
    print('タグに書き込むURL（NFC Tools の「書く」→「URL」に入れる）：')
    for ip in lan_addresses():
        print(f'  http://{ip}:{args.port}/nfc?tag=1')
    print('\n2枚目のタグは tag=2 のように番号を変えると、どのタグかが記録に残ります。')
    print('先にこのPCのブラウザで上のURLを開き、ページが出るか確かめてください。\n')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    print(f'\nNFCタグから開かれた回数：{len(seen)}回')
    print(f'結果を {CSV_PATH.name} に足しました。')


def main():
    ap = argparse.ArgumentParser(description='技術検証 V7：FeliCaとNFCタグを試す')
    sub = ap.add_subparsers(dest='test', required=True)
    f = sub.add_parser('felica', help='PaSoRiでIDmを読む')
    f.add_argument('--demo', action='store_true', help='PaSoRiなしで見本のデータで動かす')
    f.add_argument('--reader', type=int, help='使うリーダーの番号（一覧の [ ] の数字）')
    n = sub.add_parser('nfc', help='NFCタグ用のページを出す')
    n.add_argument('--port', type=int, default=8000, help='ページの番号（ポート）。初めは 8000')
    args = ap.parse_args()
    if args.test == 'felica':
        run_felica(args)
    else:
        run_nfc(args)


if __name__ == '__main__':
    main()
