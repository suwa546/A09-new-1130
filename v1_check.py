#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
使い方：
  uv run v1_check.py            つないだiPhoneを順に読み取り、設定アプリの値を入力してくらべる
  uv run v1_check.py --no-ask   読み取るだけ（設定アプリの値は入力しない）
  uv run v1_check.py --demo     iPhoneなしで、見本のデータで動きを確かめる
"""
import argparse
import csv
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSV_PATH = HERE / 'v1_results.csv'
RAW_DIR = HERE / 'v1_raw'
TIMEOUT = 90
TOLERANCE = 3

MODEL_NAMES = {
    'iPhone10,1': 'iPhone 8', 'iPhone10,4': 'iPhone 8', 'iPhone10,2': 'iPhone 8 Plus', 'iPhone10,5': 'iPhone 8 Plus',
    'iPhone10,3': 'iPhone X', 'iPhone10,6': 'iPhone X', 'iPhone11,2': 'iPhone XS', 'iPhone11,4': 'iPhone XS Max',
    'iPhone11,6': 'iPhone XS Max', 'iPhone11,8': 'iPhone XR', 'iPhone12,1': 'iPhone 11', 'iPhone12,3': 'iPhone 11 Pro',
    'iPhone12,5': 'iPhone 11 Pro Max', 'iPhone12,8': 'iPhone SE (第2世代)', 'iPhone13,1': 'iPhone 12 mini',
    'iPhone13,2': 'iPhone 12', 'iPhone13,3': 'iPhone 12 Pro', 'iPhone13,4': 'iPhone 12 Pro Max',
    'iPhone14,2': 'iPhone 13 Pro', 'iPhone14,3': 'iPhone 13 Pro Max', 'iPhone14,4': 'iPhone 13 mini',
    'iPhone14,5': 'iPhone 13', 'iPhone14,6': 'iPhone SE (第3世代)', 'iPhone14,7': 'iPhone 14',
    'iPhone14,8': 'iPhone 14 Plus', 'iPhone15,2': 'iPhone 14 Pro', 'iPhone15,3': 'iPhone 14 Pro Max',
    'iPhone15,4': 'iPhone 15', 'iPhone15,5': 'iPhone 15 Plus', 'iPhone16,1': 'iPhone 15 Pro',
    'iPhone16,2': 'iPhone 15 Pro Max', 'iPhone17,1': 'iPhone 16 Pro', 'iPhone17,2': 'iPhone 16 Pro Max',
    'iPhone17,3': 'iPhone 16', 'iPhone17,4': 'iPhone 16 Plus', 'iPhone17,5': 'iPhone 16e',
    'iPhone18,1': 'iPhone 17 Pro', 'iPhone18,2': 'iPhone 17 Pro Max', 'iPhone18,3': 'iPhone 17',
    'iPhone18,4': 'iPhone Air', 'iPhone18,5': 'iPhone 17e', 'iPhone19,2': 'iPhone 18 Pro',
    'iPhone19,3': 'iPhone 18 Pro Max', 'iPhone19,7': 'iPhone 18 Pro Max', 'iPhone19,4': 'iPhone Duo',
}

STORAGE_SIZES = [16, 32, 64, 128, 256, 512, 1024, 2048]

JAILBREAK_APPS = {
    'com.saurik.Cydia': 'Cydia', 'org.coolstar.SileoStore': 'Sileo', 'org.coolstar.sileo': 'Sileo',
    'xyz.willy.Zebra': 'Zebra', 'com.opa334.Dopamine': 'Dopamine', 'com.opa334.TrollStore': 'TrollStore',
    'com.tigisoftware.Filza': 'Filza', 'me.palera1n.palera1nLoader': 'palera1n', 'com.serena.unc0ver': 'unc0ver',
    'science.xnu.undecimus': 'unc0ver', 'org.coolstar.electra1141': 'Electra', 'com.chimera.app': 'Chimera',
}


class CommandError(Exception):
    pass


class Runner:

    def __init__(self, raw_dir=None):
        self.exe = shutil.which('pymobiledevice3')
        if not self.exe:
            raise SystemExit('pymobiledevice3 のコマンドが見つかりません。'
                             '「uv tool install --managed-python pymobiledevice3」で入れてから、'
                             'PowerShell を開き直してください。')
        self.raw_dir = raw_dir

    def run(self, args, udid=None, name=None):
        env = dict(os.environ)
        env['NO_COLOR'] = '1'
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONUTF8'] = '1'
        if udid:
            env['PYMOBILEDEVICE3_UDID'] = udid
        try:
            p = subprocess.run([self.exe, *args], capture_output=True, env=env, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise CommandError(f'{TIMEOUT}秒たっても終わりませんでした（iPhoneの画面に「信頼」の確認が出ていないか確認してください）')
        out = p.stdout.decode('utf-8', errors='replace')
        err = p.stderr.decode('utf-8', errors='replace')
        if self.raw_dir and name:
            (self.raw_dir / f'{name}.json').write_text(out or err, encoding='utf-8')
        if p.returncode != 0:
            last = [line for line in err.strip().splitlines() if line.strip()]
            raise CommandError(last[-1] if last else f'終了コード {p.returncode}')
        return parse_json(out)


def parse_json(text):
    if text.strip() == 'null':
        return {}
    start = min([i for i in (text.find('{'), text.find('[')) if i >= 0], default=-1)
    if start < 0:
        raise CommandError('出力にJSONがありません')
    return json.loads(text[start:])


class DemoRunner:

    raw_dir = None
    SAMPLE = {
        ('usbmux', 'list'): [{'Identifier': '00008110-DEMO', 'DeviceName': '見本のiPhone', 'ProductType': 'iPhone14,5',
                              'ProductVersion': '17.5', 'UniqueDeviceID': '00008110-DEMO', 'ConnectionType': 'USB'}],
        ('lockdown', 'info'): {'ProductType': 'iPhone14,5', 'ProductVersion': '17.5', 'BuildVersion': '21F79',
                               'SerialNumber': 'F2LXDEMO0001', 'InternationalMobileEquipmentIdentity': '356789012345678',
                               'InternationalMobileEquipmentIdentity2': '356789012345686', 'DeviceName': '見本のiPhone',
                               'ModelNumber': 'MLNG3', 'RegionInfo': 'J/A', 'UniqueDeviceID': '00008110-DEMO',
                               'PasswordProtected': False, 'WiFiAddress': 'a0:b1:c2:d3:e4:f5',
                               'SIMStatus': 'kCTSIMSupportSIMStatusReady',
                               'SIMTrayStatus': 'kCTSIMSupportSIMTrayInsertedWithSIM'},
        ('lockdown', 'get'): {'TotalDiskCapacity': 128000000000, 'TotalDataCapacity': 110000000000},
        ('diagnostics', 'battery'): {'CycleCount': 412, 'DesignCapacity': 3227, 'NominalChargeCapacity': 2810,
                                     'AppleRawMaxCapacity': 2795, 'CurrentCapacity': 76,
                                     'ExternalConnected': True, 'IsCharging': True,
                                     'BatteryData': {'MaximumCapacityPercent': 87, 'CycleCount': 412}},
        ('diagnostics', 'wifi'): {'IOInterfaceName': 'en0', 'IOMACAddress': 'a0:b1:c2:d3:e4:f5'},
        ('profile', 'list'): {'ProfileMetadata': {}, 'ProfileManifest': {}, 'Status': 'Acknowledged'},
        ('profile', 'cloud-configuration'): {'IsSupervised': False},
        ('apps', 'list'): {'com.apple.mobilesafari': {'CFBundleDisplayName': 'Safari'},
                           'jp.example.app': {'CFBundleDisplayName': 'サンプル'}},
    }

    def run(self, args, udid=None, name=None):
        return json.loads(json.dumps(self.SAMPLE[(args[0], args[1])]))


def find_key(d, key):
    if isinstance(d, dict):
        if key in d and d[key] is not None:
            return d[key]
        for v in d.values():
            found = find_key(v, key)
            if found is not None:
                return found
    return None


def storage_gb(total_bytes):
    gb = total_bytes / 1e9
    return min(STORAGE_SIZES, key=lambda s: abs(s - gb))


def gb_label(gb):
    return f'{gb // 1024}TB' if gb >= 1024 else f'{gb}GB'


def given_gb(text):
    num = re.sub(r'[^\d.]', '', text)
    if not num:
        return None
    v = float(num)
    return int(v * 1024) if 'T' in text.upper() else int(v)


def battery_candidates(bat):
    c = {}
    pct = find_key(bat, 'MaximumCapacityPercent')
    if pct is not None:
        c['MaximumCapacityPercent'] = float(pct)
    design = find_key(bat, 'DesignCapacity')
    if design:
        for key in ('NominalChargeCapacity', 'AppleRawMaxCapacity', 'FullChargeCapacity'):
            v = find_key(bat, key)
            if v:
                c[f'{key} ÷ DesignCapacity'] = round(v / design * 100, 1)
    return c


def read_device(runner, udid):
    res, errors = {}, {}

    def call(label, args, name):
        try:
            return runner.run(args, udid=udid, name=name)
        except CommandError as e:
            errors[label] = str(e)
            return None

    info = call('lockdown info', ['lockdown', 'info'], 'lockdown_info') or {}
    pt = info.get('ProductType')
    res['機種'] = f"{MODEL_NAMES.get(pt, '（機種名の表にない）')}（{pt}）" if pt else None
    res['IMEI'] = info.get('InternationalMobileEquipmentIdentity')
    res['IMEI2'] = info.get('InternationalMobileEquipmentIdentity2')
    res['シリアル番号'] = info.get('SerialNumber')
    res['OSのバージョン'] = info.get('ProductVersion')
    res['_端末名'] = info.get('DeviceName')

    disk = None
    for domain in ('com.apple.disk_usage', 'com.apple.disk_usage.factory'):
        disk = call('容量', ['lockdown', 'get', domain], f'disk_usage_{domain}')
        if disk and disk.get('TotalDiskCapacity'):
            errors.pop('容量', None)
            break
    total = (disk or {}).get('TotalDiskCapacity')
    res['_容量GB'] = storage_gb(total) if total else None
    res['容量'] = f'{gb_label(res["_容量GB"])}（{total:,}バイト）' if total else None

    bat = call('バッテリー', ['diagnostics', 'battery', 'single'], 'battery') or {}
    cyc = find_key(bat, 'CycleCount')
    res['充放電回数'] = int(cyc) if cyc is not None else None
    res['_最大容量の候補'] = battery_candidates(bat)
    cands = res['_最大容量の候補']
    res['バッテリー最大容量'] = (f"{next(iter(cands.values()))}%（{next(iter(cands))}）" if cands else None)

    prof = call('MDM', ['profile', 'list'], 'profile_list')
    if prof is not None:
        names = [m.get('PayloadDisplayName') or k for k, m in (prof.get('ProfileMetadata') or {}).items()]
        res['MDM（構成プロファイル）'] = f'あり：{"、".join(names)}' if names else 'なし'
    cloud = call('MDM', ['profile', 'cloud-configuration'], 'cloud_configuration')
    if cloud is not None:
        sup = cloud.get('IsSupervised') if isinstance(cloud, dict) else None
        res['監視（Supervised）'] = 'あり' if sup else 'なし'

    apps = call('ジェイルブレイク', ['apps', 'list', '--type', 'Any'], 'apps_list')
    if apps is not None:
        hits = sorted({name for bid, name in JAILBREAK_APPS.items() if bid in apps})
        res['ジェイルブレイク（目安）'] = f'改造用アプリあり：{"、".join(hits)}' if hits else f'改造用アプリなし（アプリ{len(apps)}個を確認）'

    wifi = call('Wi-Fi', ['diagnostics', 'wifi'], 'wifi')

    auto = {}
    auto['パスコード'] = check_passcode(info, errors.get('lockdown info'))
    auto['技術適格'] = check_region(info)
    auto['充電端子'] = check_connector(bat, errors.get('バッテリー'))
    auto['SIM認識'] = check_sim(info)
    auto['Wi-Fi'] = check_wifi(wifi, info, errors.get('Wi-Fi'))
    res['_自動判定'] = auto
    return res, errors


def check_passcode(info, err):
    if not info and err and re.search(r'passcode|password', err, re.IGNORECASE):
        return ('ロック中で読めない', 'あり', 'パスコードがわからないと「信頼」できず、USBでは読めない')
    pp = info.get('PasswordProtected')
    if pp is None:
        return (None, '取れない', '')
    if pp:
        return ('ロック中', 'あり', '')
    return ('ロックされていない', '未確認',
            'パスコードの有無まではわからない。設定 ＞ Face ID（Touch ID）とパスコード で確かめる')


def check_region(info):
    region = info.get('RegionInfo')
    if not region:
        return (None, '取れない', '')
    value = f"{info.get('ModelNumber') or ''}{region}"
    if region.strip().upper() == 'J/A':
        return (value, '合格（国内モデル）', '')
    return (value, '未確認', '国内モデル以外。設定 ＞ 一般 ＞ 法律に基づく情報及び認証 で技適マークを確かめる')


def check_connector(bat, err):
    ext = find_key(bat, 'ExternalConnected')
    if ext is None:
        return (None, '取れない', err or '')
    if ext:
        charging = find_key(bat, 'IsCharging')
        return ('USBの給電を認識' + ('（充電中）' if charging else ''), '合格', 'USBで通信もできている')
    return ('USBの給電を認識していない', '不合格', 'ケーブルを替えても同じなら充電端子の不良を疑う')


def check_sim(info):
    status = info.get('SIMStatus')
    tray = info.get('SIMTrayStatus')
    if status is None and tray is None:
        return (None, '取れない', '')
    value = '／'.join(str(v) for v in (status, tray) if v is not None)
    if status and 'Ready' in status:
        return (value, '合格', '')
    if (status and 'NotInserted' in status) or (tray and 'NoSIM' in tray):
        return (value, '未確認', '検査用SIMを入れて読み直す。SIMトレイのない機種（eSIMだけ）は対象外')
    return (value, '要確認', 'Ready以外の値。SIMの差し直しや、ほかのSIMで確かめる')


def check_wifi(wifi, info, err):
    mac = info.get('WiFiAddress')
    if wifi:
        name = find_key(wifi, 'IOInterfaceName') or find_key(wifi, 'BSD Name')
        value = 'Wi-Fiの部品を認識' + (f'（{name}）' if name else '') + (f'／MAC {mac}' if mac else '')
        return (value, '合格（部品）', 'つながるかはWeb検査ページの結果がWi-Fiで届いたかで確かめる')
    if err:
        return (f'MAC {mac}' if mac else None, '取れない', err)
    return (f'MAC {mac}' if mac else None, '要確認', 'Wi-Fiの部品の情報が返ってこなかった')


def normalize(s):
    return re.sub(r'[\s()（）第世代]', '', str(s)).lower()


def judge(item, read, given, res):
    if not given:
        return ('未入力', '')
    if read is None:
        return ('取れない', '')
    if item == '機種':
        name = read.split('（')[0]
        return ('一致' if normalize(given) in normalize(name) or normalize(name) in normalize(given) else '不一致', '')
    if item == '容量':
        return ('一致' if given_gb(given) == res.get('_容量GB') else '不一致', '')
    if item == 'IMEI':
        g = re.sub(r'\D', '', given)
        return ('一致' if g in (res.get('IMEI'), res.get('IMEI2')) else '不一致', '')
    if item in ('シリアル番号', 'OSのバージョン'):
        return ('一致' if normalize(given) == normalize(read) else '不一致', '')
    if item == '充放電回数':
        g = re.sub(r'\D', '', given)
        return ('一致' if g and int(g) == int(read) else '不一致', '')
    if item == 'バッテリー最大容量':
        try:
            g = float(re.sub(r'[^\d.]', '', given))
        except ValueError:
            return ('入力が数字でない', given)
        notes, ok = [], []
        for k, v in res['_最大容量の候補'].items():
            diff = abs(v - g)
            notes.append(f'{k}={v}%（差{diff:.1f}）')
            if diff <= TOLERANCE:
                ok.append(k)
        verdict = f'合格（{TOLERANCE}ポイント以内）' if ok else f'不合格（{TOLERANCE}ポイントを超える）'
        return (verdict, '／'.join(notes) + (f'　合う候補：{"、".join(ok)}' if ok else ''))
    return ('', '')


ITEMS = ['機種', '容量', 'IMEI', 'シリアル番号', 'OSのバージョン', 'バッテリー最大容量', '充放電回数']
SECURITY = ['MDM（構成プロファイル）', '監視（Supervised）', 'ジェイルブレイク（目安）']
AUTO_SECURITY = ['パスコード', '技術適格']
AUTO_TEST = ['充電端子', 'SIM認識', 'Wi-Fi']
PROMPTS = {
    '機種': '設定 ＞ 一般 ＞ 情報 の「機種名」',
    '容量': '設定 ＞ 一般 ＞ 情報 の「容量」（例：128）',
    'IMEI': '電話アプリで *#06# と入れて出るIMEI（どちらか1つ）',
    'シリアル番号': '設定 ＞ 一般 ＞ 情報 の「シリアル番号」',
    'OSのバージョン': '設定 ＞ 一般 ＞ 情報 の「iOSバージョン」（例：17.5）',
    'バッテリー最大容量': '設定 ＞ バッテリー ＞ バッテリーの状態 の「最大容量」（例：87）',
    '充放電回数': '設定 ＞ 一般 ＞ 情報 の「充放電回数」（出ない機種は空のまま）',
}


def print_auto(item, result):
    value, verdict, note = result
    print(f'  {item:<20} {value if value is not None else "× 取れない"}　→ {verdict}' + (f'（{note}）' if note else ''))


def check_one(runner, dev, ask, writer, now):
    udid = dev.get('UniqueDeviceID') or dev.get('Identifier')
    print(f"\n==== {dev.get('DeviceName') or ''}（{dev.get('ProductType') or ''}、UDID {udid}） ====")
    res, errors = read_device(runner, udid)

    print('\n[端末情報]')
    got = 0
    for item in ITEMS:
        v = res.get(item)
        got += v is not None
        print(f'  {item:<14} {v if v is not None else "× 取れない"}')
        if item == 'IMEI' and res.get('IMEI2'):
            print(f'  {"IMEI2":<14} {res["IMEI2"]}')
    if res['_最大容量の候補']:
        print('  （最大容量の候補）' + '／'.join(f'{k}={v}%' for k, v in res['_最大容量の候補'].items()))
    auto = res['_自動判定']
    print('\n[ロック・セキュリティ（B2・C2）]')
    for item in SECURITY:
        print(f'  {item:<20} {res.get(item) if res.get(item) is not None else "× 取れない"}')
    for item in AUTO_SECURITY:
        print_auto(item, auto[item])
    print('\n[自動の動作テスト（C3）]')
    for item in AUTO_TEST:
        print_auto(item, auto[item])
    for label, msg in errors.items():
        print(f'  ※ {label} を読めなかった理由：{msg}')
    print(f'\n  取れた項目：{got} / {len(ITEMS)}')

    given = {}
    if ask:
        print('\n設定アプリで見た値を入れてください（Enterで飛ばす）')
        for item in ITEMS:
            given[item] = input(f'  {item}［{PROMPTS[item]}］：').strip()

    print('\n[くらべた結果]')
    for item in ITEMS:
        verdict, note = judge(item, res.get(item), given.get(item), res)
        if ask:
            print(f'  {item:<14} {verdict}　{note}')
        writer.writerow([now, udid, res.get('_端末名') or '', item, res.get(item) if res.get(item) is not None else '取れない',
                         given.get(item, ''), verdict, note])
    for item in SECURITY:
        writer.writerow([now, udid, res.get('_端末名') or '', item, res.get(item) or '取れない', '', '', ''])
    for item in AUTO_SECURITY + AUTO_TEST:
        value, verdict, note = auto[item]
        writer.writerow([now, udid, res.get('_端末名') or '', item, value if value is not None else '取れない', '',
                         verdict, note])
    for label, msg in errors.items():
        writer.writerow([now, udid, res.get('_端末名') or '', f'エラー：{label}', msg, '', '', ''])
    print(f'\n  → V1の目安：7項目すべて取れたか＝{"はい" if got == len(ITEMS) else "いいえ"}'
          '、最大容量が3ポイント以内か＝上の「バッテリー最大容量」の判定')


def main():
    ap = argparse.ArgumentParser(description='技術検証 V1：iPhoneの情報をUSBで読み取る')
    ap.add_argument('--no-ask', action='store_true', help='設定アプリの値を入力しない')
    ap.add_argument('--demo', action='store_true', help='iPhoneなしで、見本のデータで動かす')
    args = ap.parse_args()

    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    runner = DemoRunner() if args.demo else Runner()
    try:
        devices = runner.run(['usbmux', 'list', '--usb'], name=None)
    except CommandError as e:
        raise SystemExit(f'端末の一覧を取れませんでした：{e}\niTunesが入っているか、USBケーブルを確かめてください。')
    if not devices:
        raise SystemExit('iPhoneが見つかりません。USBでつなぎ、iPhoneのロックを外して「信頼」を押してから、もう一度実行してください。')
    print(f'つながっているiPhone：{len(devices)}台' + ('（見本のデータ）' if args.demo else ''))

    new_file = not CSV_PATH.exists()
    with open(CSV_PATH, 'a', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(['日時', 'UDID', '端末名', '項目', '読み取った値', '設定アプリの値', '判定', '備考'])
        for dev in devices:
            if isinstance(dev, str):
                dev = {'UniqueDeviceID': dev}
            if not args.demo:
                udid = dev.get('UniqueDeviceID') or dev.get('Identifier')
                runner.raw_dir = RAW_DIR / f"{now.replace(':', '').replace(' ', '_')}_{udid}"
                runner.raw_dir.mkdir(parents=True, exist_ok=True)
            check_one(runner, dev, not args.no_ask, w, now + ('（見本）' if args.demo else ''))
    print(f'\n結果を {CSV_PATH.name} に足しました。' + ('' if args.demo else f'コマンドの出力は {RAW_DIR.name} フォルダにあります。'))


if __name__ == '__main__':
    main()
