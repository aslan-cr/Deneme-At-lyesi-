#!/usr/bin/env python3
"""SkyNav kar doğruluğu çalışması (yalnızca standart kütüphane).

1) Cuma ve çevresi için GERÇEK model verisi:
   - model adlarının denetimi (forecast + ensemble API),
   - uygulamanın yapacağı isteklerin ham yanıtları (.json.gz; çevrimdışı Dart testleri bunları okur),
   - Kahramanmaraş noktaları için gün gün model özeti (cuma.txt).
2) Kalibrasyon: Türkiye havalimanlarının geçmiş METAR gözlemleri (IEM arşivi) + Open-Meteo geçmiş tahminleri
   (historical-forecast) eşlenir; kar/yağmur ayrımı yöntemlerinin isabeti ölçülür, lojistik model uydurulur
   (kışlara göre çapraz doğrulama). Eşlenen örnekler ornekler.csv.gz olarak yazılır.

Kullanım: python3 skynav_snow.py <çıktı klasörü>
"""
import csv
import datetime as dt
import gzip
import io
import json
import math
import os
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

OUT = sys.argv[1] if len(sys.argv) > 1 else 'skynav_snow'
RAW = os.path.join(OUT, 'ham')
PARTS = os.environ.get('SNOW_PARTS', '12')  # '1' yalnız Cuma verisi, '2' yalnız kalibrasyon
T0 = time.time()
BUDGET = float(os.environ.get('SNOW_BUDGET_MIN', '45')) * 60  # kalibrasyon veri toplama üst süresi (iş zaman aşımına düşmesin)
os.makedirs(RAW, exist_ok=True)
UA = {'User-Agent': 'skynav-ci-check/1.0', 'Accept-Encoding': 'gzip'}
LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    LOG.append(s)
    print(s, flush=True)


def save_log(name='rapor.txt'):
    with open(os.path.join(OUT, name), 'w', encoding='utf-8') as f:
        f.write('\n'.join(LOG) + '\n')


def get(url, params=None, tries=5, timeout=240):
    if params is not None:
        url = url + '?' + urllib.parse.urlencode(params, safe=',')
    last = None
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                body = r.read()
                if r.headers.get('Content-Encoding') == 'gzip':
                    body = gzip.decompress(body)
                return r.status, body
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                if e.headers.get('Content-Encoding') == 'gzip':
                    body = gzip.decompress(body)
            except Exception:
                pass
            if e.code in (429, 500, 502, 503, 504) and k < tries - 1:
                log(f'      (HTTP {e.code}, {15 * (k + 1)} sn sonra yeniden: {body[:100]!r})')
                time.sleep(15 * (k + 1))
                continue
            return e.code, body
        except Exception as e:  # ağ hatası
            last = e
            if k < tries - 1:
                log(f'      (ag hatasi {str(e)[:80]}, yeniden)')
                time.sleep(10 * (k + 1))
                continue
    return 0, str(last).encode()


def get_json(url, params=None, **kw):
    st, body = get(url, params, **kw)
    try:
        return st, json.loads(body), body
    except Exception:
        return st, {'_raw': body[:400].decode('utf-8', 'replace')}, body


def jennings(t, rh):
    """Jennings vd. 2018 (Nature Comm.) iki değişkenli lojistik: kar olasılığı (0-1). T °C, RH %."""
    if t is None or rh is None:
        return None
    z = -10.04 + 1.41 * t + 0.09 * rh
    return 0.0 if z > 50 else 1.0 / (1.0 + math.exp(z))


def f1(v):
    return '-' if v is None else f'{v:.1f}'


def nn(xs):
    return [x for x in xs if x is not None]


# ───────────────────────────────────────────────────────── 1) Cuma verisi
DAYS = ['2026-12-10', '2026-12-11', '2026-12-12', '2026-12-13']
POINTS = [
    ('kahramanmaras', 'Kahramanmaraş (uygulama noktası)', 37.5753, 36.9228),
    ('havaalani', 'Kahramanmaraş Havaalanı LTCN', 37.53812, 36.95547),
    ('turkoglu', 'Türkoğlu', 37.38648, 36.84742),
    ('pazarcik', 'Pazarcık', 37.48949, 37.29352),
    ('andirin', 'Andırın', 37.57502, 36.35525),
    ('caglayancerit', 'Çağlayancerit', 37.74997, 37.29278),
    ('elbistan', 'Elbistan', 38.20223, 37.1903),
    ('afsin', 'Afşin', 38.24385, 36.91529),
    ('ekinozu', 'Ekinözü', 38.06067, 37.18941),
    ('goksun', 'Göksun', 38.02131, 36.49456),
    ('nurhak', 'Nurhak', 37.96615, 37.44219),
    ('yedikuyular', 'Yedikuyular Kayak Merkezi', 37.64449, 37.04049),
]
DET = ['best_match', 'ecmwf_ifs025', 'ecmwf_ifs', 'ecmwf_aifs025_single', 'icon_seamless', 'icon_eu', 'icon_global',
       'gfs_seamless', 'gfs_global', 'gem_seamless', 'ukmo_seamless', 'ukmo_global_deterministic_10km',
       'meteofrance_seamless', 'meteofrance_arpege_europe', 'jma_seamless', 'cma_grapes_global', 'bom_access_global',
       'kma_seamless', 'knmi_seamless', 'dmi_seamless', 'metno_seamless', 'italia_meteo_arpae_icon_2i']
ENS = ['icon_seamless', 'gfs_seamless', 'ecmwf_ifs025', 'ecmwf_aifs025', 'gem_global', 'ukmo_global_ensemble_20km',
       'bom_access_global_ensemble', 'icon_eu', 'icon_global', 'gfs025']
HV = 'temperature_2m,relative_humidity_2m,precipitation,snowfall,freezing_level_height,weather_code'

PRESSURE = [1000, 925, 850, 700, 500, 300]
APP_HOURLY = ['temperature_2m', 'relative_humidity_2m', 'precipitation', 'snowfall', 'weather_code', 'pressure_msl',
              'wind_speed_10m', 'wind_direction_10m', 'wind_gusts_10m', 'cloud_cover', 'cloud_cover_high', 'visibility',
              'cape', 'uv_index', 'freezing_level_height', 'snow_depth', 'precipitation_probability',
              'soil_temperature_0cm', 'soil_temperature_6cm', 'soil_temperature_18cm', 'soil_temperature_54cm'] + [
    v for lv in PRESSURE for v in (f'temperature_{lv}hPa', f'relative_humidity_{lv}hPa', f'wind_speed_{lv}hPa', f'geopotential_height_{lv}hPa')]
APP_CURRENT = 'temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,snowfall,weather_code,cloud_cover,pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m'
APP_DAILY = 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,snowfall_sum,wind_speed_10m_max,sunrise,sunset,precipitation_probability_max'


def by_day(times, vals):
    out = {}
    for t, v in zip(times, vals):
        out.setdefault(t[:10], []).append(v)
    return out


def day_summary(h, suffix=''):
    """Günlük: yağış (mm), kar (cm, Open-Meteo 0,7), en düşük/yüksek sıcaklık, karlı saat, yağışta ort. RH."""
    times = h.get('time', [])
    def ser(k):
        return h.get(k + suffix) or [None] * len(times)
    P, S, T, RH = ser('precipitation'), ser('snowfall'), ser('temperature_2m'), ser('relative_humidity_2m')
    res = {}
    for d in DAYS:
        idx = [i for i, t in enumerate(times) if t.startswith(d)]
        if not idx:
            continue
        p = nn([P[i] for i in idx]); s = nn([S[i] for i in idx]); t = nn([T[i] for i in idx])
        wet = [i for i in idx if (P[i] or 0) >= .1]
        rh = nn([RH[i] for i in wet])
        res[d] = dict(P=sum(p) if p else None, S=sum(s) if s else None, Tmin=min(t) if t else None, Tmax=max(t) if t else None,
                      snowH=sum(1 for i in idx if (S[i] or 0) >= .1), wetH=len(wet), rh=sum(rh) / len(rh) if rh else None,
                      n=len(p))
    return res


def part1():
    city = POINTS[0]
    log('=' * 100)
    log('1A) DETERMINISTIK MODEL ADLARI (Kahramanmaraş noktası, tek tek)')
    valid_det = []
    for m in DET:
        st, j, _ = get_json('https://api.open-meteo.com/v1/forecast', {
            'latitude': city[2], 'longitude': city[3], 'hourly': HV, 'models': m, 'forecast_days': 5, 'timezone': 'auto'})
        if st != 200:
            log(f'  {m:34s} HTTP {st} {str(j.get("reason", j.get("_raw", "")))[:120]}')
            continue
        h = j.get('hourly', {})
        cnt = {k: sum(1 for v in h.get(k, []) if v is not None) for k in HV.split(',')}
        ds = day_summary(h)
        fr = ds.get('2026-12-11', {})
        ok = cnt['precipitation'] > 24 and cnt['temperature_2m'] > 24
        if ok and m != 'best_match':
            valid_det.append(m)
        log(f'  {m:34s} OK  yukseklik {j.get("elevation")} | dolu saat {cnt} | Cuma P {f1(fr.get("P"))} mm, kar {f1(fr.get("S"))} cm, T {f1(fr.get("Tmin"))}..{f1(fr.get("Tmax"))}')
        time.sleep(.3)
    log('  gecerli: ' + ','.join(valid_det))

    log('')
    log('1B) ENSEMBLE MODEL ADLARI (Kahramanmaraş noktası, tek tek)')
    valid_ens = []
    for m in ENS:
        st, j, _ = get_json('https://ensemble-api.open-meteo.com/v1/ensemble', {
            'latitude': city[2], 'longitude': city[3], 'hourly': 'temperature_2m,relative_humidity_2m,precipitation,snowfall',
            'models': m, 'forecast_days': 4, 'timezone': 'auto'})
        if st != 200:
            log(f'  {m:30s} HTTP {st} {str(j.get("reason", j.get("_raw", "")))[:120]}')
            continue
        h = j.get('hourly', {})
        keys = [k for k in h if k != 'time']
        pk = [k for k in keys if k.startswith('precipitation')]
        filled = {v: sum(1 for k in keys if k.startswith(v) and any(x is not None for x in h[k])) for v in ('temperature_2m', 'relative_humidity_2m', 'precipitation', 'snowfall')}
        tot = []
        for k in pk:
            sfx = k[len('precipitation'):]
            ds = day_summary({'time': h['time'], 'precipitation': h[k], 'snowfall': h.get('snowfall' + sfx), 'temperature_2m': h.get('temperature_2m' + sfx)})
            fr = ds.get('2026-12-11')
            if fr and fr['P'] is not None:
                tot.append((fr['P'], fr['S'] or 0))
        tot.sort()
        ps = sorted(p for p, _ in tot); ss = sorted(s for _, s in tot)
        def q(a, x):
            return a[min(len(a) - 1, int(x * (len(a) - 1) + .5))] if a else None
        if filled['precipitation'] > 0:
            valid_ens.append(m)
        log(f'  {m:30s} OK  uye(seri) {len(pk)} dolu {filled} | ornek anahtarlar {keys[:3]}')
        if tot:
            log(f'      Cuma yagis p10/p50/p90 {f1(q(ps,.1))}/{f1(q(ps,.5))}/{f1(q(ps,.9))} mm | kar {f1(q(ss,.1))}/{f1(q(ss,.5))}/{f1(q(ss,.9))} cm | >=1cm uye %{100*sum(1 for s in ss if s>=1)/len(ss):.0f}')
        time.sleep(.3)
    log('  gecerli: ' + ','.join(valid_ens))
    save_log()

    # 1C) uygulama istekleri (ham) + 1D) özet
    det_set = [m for m in ['ecmwf_ifs025', 'gfs_seamless', 'icon_seamless', 'gem_seamless', 'ukmo_seamless', 'meteofrance_seamless',
                           'ecmwf_ifs', 'ecmwf_aifs025_single', 'jma_seamless', 'cma_grapes_global', 'bom_access_global', 'kma_seamless'] if m in valid_det]
    ens_set = [m for m in ['icon_seamless', 'gfs_seamless', 'ecmwf_ifs025', 'ecmwf_aifs025', 'gem_global', 'ukmo_global_ensemble_20km',
                           'bom_access_global_ensemble'] if m in valid_ens]
    log('')
    log('1C) HAM YANITLAR: modeller ' + ','.join(det_set) + ' | ensemble ' + ','.join(ens_set))
    cuma = []
    for slug, name, lat, lon in POINTS:
        st1, j1, b1 = get_json('https://api.open-meteo.com/v1/forecast', {
            'latitude': lat, 'longitude': lon, 'current': APP_CURRENT, 'minutely_15': 'precipitation,snowfall',
            'hourly': ','.join(APP_HOURLY), 'daily': APP_DAILY, 'past_days': 3, 'wind_speed_unit': 'ms', 'timezone': 'auto'})
        st2, j2, b2 = get_json('https://api.open-meteo.com/v1/forecast', {
            'latitude': lat, 'longitude': lon, 'models': ','.join(det_set),
            'hourly': 'temperature_2m,relative_humidity_2m,precipitation,snowfall', 'daily': 'temperature_2m_max,temperature_2m_min',
            'past_days': 1, 'timezone': 'auto'})
        st3, j3, b3 = get_json('https://ensemble-api.open-meteo.com/v1/ensemble', {
            'latitude': lat, 'longitude': lon, 'models': ','.join(ens_set),
            'hourly': 'temperature_2m,relative_humidity_2m,precipitation,snowfall', 'timezone': 'auto'})
        for tag, st, b in (('f', st1, b1), ('mm', st2, b2), ('ens', st3, b3)):
            if st == 200:
                with gzip.open(os.path.join(RAW, f'{slug}_{tag}.json.gz'), 'wb') as g:
                    g.write(b)
        log(f'  {name}: forecast {st1} ({len(b1)//1024} KB) models {st2} ({len(b2)//1024} KB) ensemble {st3} ({len(b3)//1024} KB) | yukseklik {j1.get("elevation")}')
        # özet
        cuma.append('=' * 100)
        cuma.append(f'{name}  ({lat}, {lon})  yukseklik {j1.get("elevation")} m')
        if st1 == 200:
            h = j1['hourly']
            ds = day_summary(h)
            fl = by_day(h['time'], h.get('freezing_level_height', []))
            for d in DAYS:
                x = ds.get(d)
                if x:
                    f = nn(fl.get(d, []))
                    cuma.append(f'  best_match {d}: yagis {f1(x["P"])} mm, kar {f1(x["S"])} cm ({x["snowH"]} karli saat), T {f1(x["Tmin"])}..{f1(x["Tmax"])}, yagista RH {f1(x["rh"])}, donma seviyesi {f1(min(f)) if f else "-"}..{f1(max(f)) if f else "-"} m')
        if st2 == 200:
            for m in det_set:
                ds = day_summary(j2['hourly'], '_' + m)
                cuma.append('  ' + m.ljust(22) + ' | '.join(f'{d[8:]}: {f1(x["P"])}mm {f1(x["S"])}cm {f1(x["Tmin"])}..{f1(x["Tmax"])}°' for d, x in ds.items() if x['n']))
        if st3 == 200:
            h = j3['hourly']
            pk = [k for k in h if k.startswith('precipitation')]
            for d in DAYS:
                ps, ss, sj = [], [], []
                for k in pk:
                    sfx = k[len('precipitation'):]
                    T = h.get('temperature_2m' + sfx) or []
                    R = h.get('relative_humidity_2m' + sfx) or []
                    S = h.get('snowfall' + sfx) or []
                    idx = [i for i, t in enumerate(h['time']) if t.startswith(d)]
                    if not idx or all(h[k][i] is None for i in idx):
                        continue
                    p = sum(h[k][i] or 0 for i in idx)
                    s = sum((S[i] or 0) for i in idx if i < len(S))
                    # yerin yüksekliğinde Jennings ile kar (10:1 değil, Open-Meteo gibi 0,7 cm/mm)
                    sjv = 0.0
                    for i in idx:
                        pi = h[k][i] or 0
                        if pi <= 0:
                            continue
                        t = T[i] if i < len(T) else None
                        r = R[i] if i < len(R) and R[i] is not None else 90
                        pj = jennings(t, r)
                        if pj is not None:
                            sjv += pi * pj * .7
                    ps.append(p); ss.append(s); sj.append(sjv)
                if not ps:
                    continue
                ps.sort(); ss.sort(); sj.sort()
                def q(a, x):
                    return a[min(len(a) - 1, int(x * (len(a) - 1) + .5))]
                cuma.append(f'  ENSEMBLE {d} ({len(ps)} uye): yagis p10/p50/p90 {f1(q(ps,.1))}/{f1(q(ps,.5))}/{f1(q(ps,.9))} mm | kar(model) {f1(q(ss,.1))}/{f1(q(ss,.5))}/{f1(q(ss,.9))} cm, >=1cm %{100*sum(1 for s in ss if s>=1)/len(ss):.0f} | kar(Jennings,yerde) {f1(q(sj,.1))}/{f1(q(sj,.5))}/{f1(q(sj,.9))} cm, >=1cm %{100*sum(1 for s in sj if s>=1)/len(sj):.0f}')
        # şehir için Cuma saatlik tablo
        if slug in ('kahramanmaras', 'goksun') and st1 == 200:
            h = j1['hourly']
            cuma.append('  saatlik (best_match): saat T RH yagis kar donma-sev 850hPa-T')
            for i, t in enumerate(h['time']):
                if t[:10] in ('2026-12-10', '2026-12-11', '2026-12-12') and (h['precipitation'][i] or 0) >= .1:
                    cuma.append(f'    {t} {f1(h["temperature_2m"][i])} {f1(h["relative_humidity_2m"][i])} {f1(h["precipitation"][i])} {f1(h["snowfall"][i])} {f1(h["freezing_level_height"][i])} {f1(h["temperature_850hPa"][i])}')
        with open(os.path.join(OUT, 'cuma.txt'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(cuma) + '\n')
        time.sleep(.5)
    save_log()
    return det_set


# ───────────────────────────────────────────────────────── 2) Kalibrasyon
STATIONS = {  # yedek koordinatlar (IEM listesi alınamazsa)
    'LTCN': (37.5388, 36.9535, 525), 'LTAJ': (36.9472, 37.4787, 703), 'LTAT': (38.4354, 38.0910, 862),
    'LTAU': (38.7704, 35.4954, 1054), 'LTAC': (40.1281, 32.9951, 953), 'LTAN': (37.9790, 32.5619, 1031),
    'LTCA': (38.6069, 39.2914, 916), 'LTAZ': (38.7719, 34.5345, 945), 'LTFJ': (40.8986, 29.3092, 95),
    'LTFM': (41.2622, 28.7428, 99), 'LTCS': (37.4457, 38.8956, 818), 'LTAP': (40.8293, 35.5220, 534),
    'LTAR': (39.8138, 36.9035, 1588), 'LTCD': (39.7102, 39.5270, 1153), 'LTCE': (39.9565, 41.1702, 1757),
    'LTCP': (37.7314, 38.4689, 683), 'LTCC': (37.8939, 40.2010, 686), 'LTBY': (39.8099, 30.5194, 789),
    'LTCI': (38.4682, 43.3323, 1669), 'LTCF': (40.5622, 43.1150, 1795), 'LTCK': (38.7478, 41.6612, 1268),
    'LTBA': (40.9769, 28.8146, 50), 'LTAI': (36.8987, 30.8005, 54), 'LTBJ': (38.2924, 27.1570, 125),
}
WINTERS = [('2022-11-15', '2023-03-31'), ('2023-11-15', '2024-03-31'), ('2024-11-15', '2025-03-31'),
           ('2025-11-15', '2026-03-31'), ('2026-11-01', '2026-12-07')]
CAL_MODELS = ['best_match', 'ecmwf_ifs025', 'icon_seamless', 'gfs_seamless', 'gem_seamless', 'ukmo_seamless', 'meteofrance_seamless']
W = {'best_match': .30, 'ecmwf_ifs025': .30, 'icon_seamless': .15, 'gfs_seamless': .15, 'gem_seamless': .10, 'ukmo_seamless': .15, 'meteofrance_seamless': .10}
SOLID = {'SN', 'SG', 'PL', 'GS'}
LIQUID = {'RA', 'DZ'}
DESC = ('MI', 'PR', 'BC', 'DR', 'BL', 'SH', 'TS', 'FZ')


def obs_phase(wx):
    """METAR hava grubundan kar oranı: 1 kar, 0 yağmur, .5 karışık; yağış yoksa None."""
    solid = liquid = False
    for tok in wx.split():
        tok = tok.lstrip('+-')
        if not tok or tok.startswith('VC') or tok.startswith('RE'):
            continue
        if tok.startswith('BL') or tok.startswith('DR'):
            continue  # savrulan kar yağış değil
        fz = False
        while tok[:2] in DESC:
            fz = fz or tok[:2] == 'FZ'
            tok = tok[2:]
        codes = {tok[i:i + 2] for i in range(0, len(tok), 2)}
        if codes & SOLID:
            solid = True
        if codes & LIQUID:
            liquid = True
    if solid and liquid:
        return .5
    if solid:
        return 1.0
    if liquid:
        return 0.0
    return None


def iem_meta():
    st, j, _ = get_json('https://mesonet.agron.iastate.edu/geojson/network/TR__ASOS.geojson')
    out = {}
    if st == 200:
        for f in j.get('features', []):
            p = f.get('properties', {})
            sid = p.get('sid') or p.get('id')
            c = (f.get('geometry') or {}).get('coordinates') or [None, None]
            if sid and c[0] is not None:
                out[sid] = (c[1], c[0], p.get('elevation'))
    log(f'IEM TR__ASOS istasyon listesi: HTTP {st}, {len(out)} istasyon')
    return out


def iem_obs(icao):
    params = [('station', icao)] + [('data', d) for d in ('tmpf', 'dwpf', 'relh', 'wxcodes')] + [
        ('year1', 2022), ('month1', 11), ('day1', 1), ('year2', 2026), ('month2', 12), ('day2', 9),
        ('tz', 'Etc/UTC'), ('format', 'onlycomma'), ('latlon', 'no'), ('elev', 'no'), ('missing', 'M'), ('trace', 'T'),
        ('direct', 'no'), ('report_type', 3), ('report_type', 4)]
    st, body = get('https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?' + urllib.parse.urlencode(params), timeout=300)
    rows = []
    if st != 200:
        log(f'  {icao}: IEM HTTP {st} {body[:120]!r}')
        return rows
    rd = csv.DictReader(io.StringIO(body.decode('utf-8', 'replace')))
    best = {}
    total = 0
    for r in rd:
        total += 1
        wx = r.get('wxcodes') or 'M'
        if wx == 'M':
            continue
        y = obs_phase(wx)
        if y is None:
            continue
        try:
            t = dt.datetime.strptime(r['valid'], '%Y-%m-%d %H:%M')
        except Exception:
            continue
        if t.month not in (11, 12, 1, 2, 3, 4):
            continue
        hr = (t + dt.timedelta(minutes=30)).replace(minute=0)
        off = abs((t - hr).total_seconds())
        def fl(k):
            try:
                return float(r[k])
            except Exception:
                return None
        tf = fl('tmpf')
        rec = dict(hour=hr, y=y, wx=wx, T=None if tf is None else (tf - 32) * 5 / 9, RH=fl('relh'), off=off)
        if hr not in best or off < best[hr]['off']:
            best[hr] = rec
    rows = sorted(best.values(), key=lambda r: r['hour'])
    log(f'  {icao}: {total} METAR, yagisli saat {len(rows)} (kar {sum(1 for r in rows if r["y"]==1)}, yagmur {sum(1 for r in rows if r["y"]==0)}, karisik {sum(1 for r in rows if r["y"]==.5)})')
    return rows


def om_hist(lat, lon, a, b, models, elev=None):
    q = {'latitude': lat, 'longitude': lon, 'start_date': a, 'end_date': b,
         'hourly': 'temperature_2m,relative_humidity_2m,precipitation,snowfall,freezing_level_height',
         'models': ','.join(models), 'timezone': 'GMT'}
    if elev is not None:
        q['elevation'] = elev  # sıcaklık istasyonun GERÇEK yüksekliğine indirgensin (uygulamada da yerin yüksekliği)
    st, j, _ = get_json('https://historical-forecast-api.open-meteo.com/v1/forecast', q, tries=4, timeout=150)
    return st, j


def wmean(d):
    sw = sv = 0.0
    for k, v in d.items():
        w = W.get(k, .1)
        sw += w; sv += w * v
    return sv / sw if sw else None


def logit(p):
    p = min(max(p, .02), .98)
    return math.log(p / (1 - p))


def sig(z):
    return 1 / (1 + math.exp(-max(-50, min(50, z))))


def fit_logistic(X, y, l2=1e-3, iters=30):
    """IRLS (kesirli y destekli). X: satırlar (sabit terim dahil)."""
    n = len(X[0])
    b = [0.0] * n
    for _ in range(iters):
        H = [[l2 if i == j and i > 0 else 0.0 for j in range(n)] for i in range(n)]
        g = [0.0] * n
        for x, t in zip(X, y):
            p = sig(sum(bi * xi for bi, xi in zip(b, x)))
            w = max(p * (1 - p), 1e-6)
            for i in range(n):
                g[i] += (t - p) * x[i]
                for j in range(n):
                    H[i][j] += w * x[i] * x[j]
        for i in range(1, n):
            g[i] -= l2 * b[i]
        # çöz H d = g
        A = [row[:] + [gi] for row, gi in zip(H, g)]
        for c in range(n):
            piv = max(range(c, n), key=lambda r: abs(A[r][c]))
            A[c], A[piv] = A[piv], A[c]
            if abs(A[c][c]) < 1e-12:
                return b
            for r in range(n):
                if r != c:
                    f = A[r][c] / A[c][c]
                    for k in range(c, n + 1):
                        A[r][k] -= f * A[c][k]
        d = [A[i][n] / A[i][i] for i in range(n)]
        b = [bi + di for bi, di in zip(b, d)]
        if max(abs(x) for x in d) < 1e-6:
            break
    return b


def scores(pairs):
    if not pairs:
        return 'n=0'
    br = sum((f - y) ** 2 for f, y in pairs) / len(pairs)
    pure = [(f, y) for f, y in pairs if y in (0.0, 1.0)]
    acc = sum((f >= .5) == (y == 1.0) for f, y in pure) / len(pure) if pure else float('nan')
    sn = [(f, y) for f, y in pure if y == 1.0]
    rn = [(f, y) for f, y in pure if y == 0.0]
    hit = sum(f >= .5 for f, _ in sn) / len(sn) if sn else float('nan')
    fa = sum(f >= .5 for f, _ in rn) / len(rn) if rn else float('nan')
    return f'n={len(pairs):5d} Brier {br:.4f} | dogru %{100*acc:5.1f} | kar yakalama %{100*hit:5.1f} | yagmura kar deme %{100*fa:5.1f}'


def part2(det_valid, evaluate_after=True):
    log('')
    log('=' * 100)
    log('2) KALIBRASYON: METAR (IEM) + Open-Meteo gecmis tahmin')
    models = list(CAL_MODELS)
    samples = []
    shard, shards = int(os.environ.get('SNOW_SHARD', '0')), int(os.environ.get('SNOW_SHARDS', '1'))
    mine = {k: v for i, (k, v) in enumerate(STATIONS.items()) if i % shards == shard}
    log(f'  parca {shard}/{shards}: {",".join(mine)}')
    # METAR indirmeleri arka planda (2 eş zamanlı), Open-Meteo istekleri sırayla
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=2)
    futs = {icao: pool.submit(iem_obs, icao) for icao in mine}
    for icao, fb in mine.items():
        if time.time() - T0 > BUDGET:
            log(f'  sure butcesi doldu ({BUDGET/60:.0f} dk): {icao} ve sonrasi atlandi, eldeki orneklerle devam')
            break
        lat, lon, elev = fb  # bilinen havalimanı koordinatı ve yüksekliği (IEM listesindeki bazıları kaymış)
        try:
            obs = futs[icao].result(timeout=max(30, BUDGET - (time.time() - T0)))
        except Exception as e:
            log(f'  {icao}: IEM hata {e}')
            continue
        if len(obs) < 5:
            continue
        for a, b in WINTERS:
            ws = [o for o in obs if a <= o['hour'].strftime('%Y-%m-%d') <= b]
            if not ws:
                continue
            ms = models
            st, j = om_hist(lat, lon, a, b, ms, elev)
            if st != 200:
                log(f'    {icao} {a}: HTTP {st} {str(j.get("reason", j.get("_raw", "")))[:150]} -> temel modellerle yeniden')
                ms = ['best_match', 'ecmwf_ifs025', 'icon_seamless', 'gfs_seamless', 'gem_seamless']
                st, j = om_hist(lat, lon, a, b, ms, elev)
                if st != 200:
                    log(f'    {icao} {a}: yine HTTP {st}; atlandi')
                    continue
            h = j.get('hourly', {})
            idx = {t: i for i, t in enumerate(h.get('time', []))}
            dem = j.get('elevation')
            def v(k, m, i):
                s = h.get(f'{k}_{m}')
                return s[i] if s is not None and 0 <= i < len(s) else None
            n0 = len(samples)
            for o in ws:
                i = idx.get(o['hour'].strftime('%Y-%m-%dT%H:%M'))
                if i is None:
                    continue
                rec = dict(st=icao, time=o['hour'].strftime('%Y-%m-%dT%H'), winter=a[:4], y=o['y'], wx=o['wx'], Tobs=o['T'], RHobs=o['RH'],
                           elev=dem, selev=elev)
                for m in ms:
                    rec[f'T_{m}'] = v('temperature_2m', m, i)
                    rec[f'RH_{m}'] = v('relative_humidity_2m', m, i)
                    rec[f'P1_{m}'] = v('precipitation', m, i)
                    p3 = nn([v('precipitation', m, k) for k in (i - 1, i, i + 1)])
                    s3 = nn([v('snowfall', m, k) for k in (i - 1, i, i + 1)])
                    rec[f'P3_{m}'] = sum(p3) if p3 else None
                    rec[f'S3_{m}'] = sum(s3) if s3 else None
                    rec[f'FL_{m}'] = v('freezing_level_height', m, i)
                samples.append(rec)
            log(f'    {icao} {a}..{b}: {len(samples)-n0} ornek (modeller {",".join(ms)}) DEM {dem} m')
            time.sleep(1.0)
        save_log()
    if not samples:
        log('ornek yok')
        return
    # CSV
    keys = sorted({k for r in samples for k in r})
    with gzip.open(os.path.join(OUT, 'ornekler.csv.gz'), 'wt', encoding='utf-8', newline='') as g:
        w = csv.DictWriter(g, fieldnames=keys)
        w.writeheader()
        for r in samples:
            w.writerow(r)
    if evaluate_after:
        evaluate(samples)


def load_samples(d):
    out = []
    for root, _, files in os.walk(d):
        for fn in sorted(files):
            if not fn.endswith('.csv.gz'):
                continue
            with gzip.open(os.path.join(root, fn), 'rt', encoding='utf-8') as g:
                for r in csv.DictReader(g):
                    rec = {}
                    for k, v in r.items():
                        if k in ('st', 'time', 'winter', 'wx'):
                            rec[k] = v
                        elif v in ('', None):
                            rec[k] = None
                        else:
                            try:
                                rec[k] = float(v)
                            except ValueError:
                                rec[k] = v
                    out.append(rec)
    log(f'{d}: {len(out)} ornek okundu; istasyonlar {sorted({r["st"] for r in out})}')
    return out


def feats(r):
    """Yöntemlerin girdileri; ortak tahmin ağırlıkları uygulamadakiyle aynı."""
    Ts = {m[2:]: r[m] for m in r if m.startswith('T_') and r[m] not in (None, '')}
    RHs = {m[3:]: r[m] for m in r if m.startswith('RH_') and r[m] not in (None, '')}
    Tb = wmean({k: float(v) for k, v in Ts.items()})
    RHb = wmean({k: float(v) for k, v in RHs.items()})
    rat = {}
    for m in Ts:
        p3, s3 = r.get(f'P3_{m}'), r.get(f'S3_{m}')
        if p3 not in (None, '') and s3 not in (None, '') and float(p3) >= .1:
            rat[m] = min(1.0, float(s3) / .7 / float(p3))
    rb = None
    p3b, s3b = r.get('P3_best_match'), r.get('S3_best_match')
    if p3b not in (None, '') and s3b not in (None, '') and float(p3b) >= .1:
        rb = min(1.0, float(s3b) / .7 / float(p3b))
    fl = r.get('FL_best_match')
    fl = float(fl) if fl not in (None, '') else None
    el = r.get('elev')
    el = float(el) if el not in (None, '') else None
    return dict(Tb=Tb, RHb=RHb, rm=wmean(rat) if rat else None, nrat=len(rat), rb=rb,
                Tbest=float(r['T_best_match']) if r.get('T_best_match') not in (None, '') else None,
                RHbest=float(r['RH_best_match']) if r.get('RH_best_match') not in (None, '') else None,
                hfl=(fl - el) if fl is not None and el is not None else None,
                Tobs=r.get('Tobs'), RHobs=r.get('RHobs'))


def evaluate(samples):
    rows = []
    for r in samples:
        f = feats(r)
        if f['Tb'] is None or f['RHb'] is None:
            continue
        rows.append((r, f))
    log('')
    log(f'Toplam eslenmis ornek: {len(rows)}')
    both = [(r, f) for r, f in rows if f['rb'] is not None and f['rm'] is not None and f['hfl'] is not None]
    log(f'Tum yontemlerin hesaplanabildigi (modeller de yagis goruyor): {len(both)}')

    def show(title, sel):
        log('')
        log(f'--- {title} ---')
        meths = {
            'Open-Meteo tek model (simdiki uygulama)': lambda f: f['rb'],
            'Modellerin ortalama kar orani': lambda f: f['rm'],
            'Jennings (tek model T/RH)': lambda f: jennings(f['Tbest'], f['RHbest']),
            'Jennings (ortak T/RH, yerin yuksekligi)': lambda f: jennings(f['Tb'], f['RHb']),
            'Yari yari: Jennings(ortak) + model orani': lambda f: .5 * jennings(f['Tb'], f['RHb']) + .5 * f['rm'],
            'Uygulama gecici katsayilar (7.06,-1.04,-.071,.42)': lambda f: sig(7.06 - 1.04 * f['Tb'] - .071 * f['RHb'] + .42 * logit(f['rm'])),
            'Jennings (gozlenen T/RH; ust sinir)': lambda f: jennings(f['Tobs'], f['RHobs']) if f['Tobs'] not in (None, '') and f['RHobs'] not in (None, '') else None,
        }
        for name, fn in meths.items():
            pairs = []
            for r, f in sel:
                p = fn(f)
                if p is not None:
                    pairs.append((p, r['y']))
            log(f'  {name:44s} {scores(pairs)}')
    show('Hepsi (modeller yagis goruyor)', both)
    show('Zor bolge: ortak T -1..+4 °C', [(r, f) for r, f in both if -1 <= f['Tb'] <= 4])
    show('Kahramanmaras LTCN', [(r, f) for r, f in both if r['st'] == 'LTCN'])
    show('Alcak (<700 m)', [(r, f) for r, f in both if (f.get('hfl') is not None) and r['elev'] is not None and float(r['elev']) < 700])

    # Lojistik model: kışa göre çapraz doğrulama
    def X1(f):
        return [1.0, f['Tb'], f['RHb']]
    def X2(f):
        return [1.0, f['Tb'], f['RHb'], logit(f['rm'])]
    def X3(f):
        return [1.0, f['Tb'], f['RHb'], logit(f['rm']), max(-10, min(30, f['hfl'] / 100))]
    log('')
    log('--- Lojistik model (kis bazli capraz dogrulama; test kisi egitimde yok) ---')
    winters = sorted({r['winter'] for r, _ in both})
    for name, X in (('T+RH', X1), ('T+RH+model orani', X2), ('T+RH+model orani+donma seviyesi', X3)):
        pairs, hard = [], []
        for wtest in winters:
            tr = [(r, f) for r, f in both if r['winter'] != wtest]
            te = [(r, f) for r, f in both if r['winter'] == wtest]
            if len(tr) < 50 or not te:
                continue
            b = fit_logistic([X(f) for _, f in tr], [r['y'] for r, _ in tr])
            for r, f in te:
                p = sig(sum(bi * xi for bi, xi in zip(b, X(f))))
                pairs.append((p, r['y']))
                if -1 <= f['Tb'] <= 4:
                    hard.append((p, r['y']))
        bfull = fit_logistic([X(f) for _, f in both], [r['y'] for r, _ in both])
        log(f'  {name:36s} {scores(pairs)}')
        log(f'  {"   (zor bolge -1..+4)":36s} {scores(hard)}')
        log(f'     katsayilar (tum veri): {[round(x, 4) for x in bfull]}')
        log(f'KATSAYI {name} {json.dumps([round(x, 5) for x in bfull])}')
    save_log()


def main():
    det = []
    if '1' in PARTS:
        try:
            det = part1()
        except Exception:
            log('BOLUM 1 HATA:\n' + traceback.format_exc())
        save_log()
    if '2' in PARTS or 'c' in PARTS:
        try:
            part2(det, evaluate_after='2' in PARTS)
        except Exception:
            log('BOLUM 2 HATA:\n' + traceback.format_exc())
        save_log()
    if 'e' in PARTS:
        try:
            evaluate(load_samples(os.environ.get('SNOW_SAMPLES_DIR', 'parcalar')))
        except Exception:
            log('DEGERLENDIRME HATA:\n' + traceback.format_exc())
        save_log()
    os._exit(0)  # arka plandaki METAR indirmeleri beklenmesin


if __name__ == '__main__':
    main()
