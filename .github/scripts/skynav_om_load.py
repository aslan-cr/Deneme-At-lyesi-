# SkyNav canlı testinin Open-Meteo istek dizisini curl ile aynen tekrarlar; her isteğin durum/süresini yazar.
# Amaç: canlı testteki takılmalar sunucu/IP tarafında mı (curl da takılır) yoksa Dart istemcisinde mi (curl takılmaz)?
import concurrent.futures as cf, subprocess, time, sys, json

LL = [(37.5753, 36.9228, 'Kahramanmaras'), (41.0082, 28.9784, 'Istanbul'), (39.9334, 32.8597, 'Ankara'),
      (38.4237, 27.1428, 'Izmir'), (39.9043, 41.2679, 'Erzurum'),
      (37.5753, 36.9228, 'KM merkez'), (37.53812, 36.95547, 'Havaalani'), (37.38648, 36.84742, 'Turkoglu'),
      (37.57502, 36.35525, 'Andirin'), (38.20223, 37.1903, 'Elbistan'), (38.24385, 36.91529, 'Afsin'),
      (38.02131, 36.49456, 'Goksun'), (37.64449, 37.04049, 'Yedikuyular')]
PL = ''.join(f',temperature_{l}hPa,relative_humidity_{l}hPa,wind_speed_{l}hPa,geopotential_height_{l}hPa' for l in (1000, 925, 850, 700, 500, 300))
CUR = 'temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,snowfall,weather_code,cloud_cover,pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m'
HR = ('temperature_2m,relative_humidity_2m,precipitation,snowfall,weather_code,pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m,'
      'cloud_cover,cloud_cover_high,visibility,cape,uv_index,freezing_level_height,snow_depth,precipitation_probability,soil_temperature_0cm,'
      'soil_temperature_6cm,soil_temperature_18cm,soil_temperature_54cm' + PL)
DY = 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,snowfall_sum,wind_speed_10m_max,sunrise,sunset,precipitation_probability_max'

def urls(la, lo):
    ll = f'latitude={la:.4f}&longitude={lo:.4f}'
    return {
        'ana': f'https://api.open-meteo.com/v1/forecast?{ll}&current={CUR}&minutely_15=precipitation,snowfall&hourly={HR}&daily={DY}&past_days=3&wind_speed_unit=ms&timezone=auto',
        'modeller': f'https://api.open-meteo.com/v1/forecast?{ll}&models=ecmwf_ifs025,gfs_seamless,icon_seamless,gem_seamless,ukmo_seamless,meteofrance_seamless&hourly=temperature_2m,relative_humidity_2m,precipitation,snowfall&daily=temperature_2m_max,temperature_2m_min&past_days=1&timezone=auto',
        'ensemble': f'https://ensemble-api.open-meteo.com/v1/ensemble?{ll}&models=gfs_seamless,icon_seamless,ecmwf_ifs025&hourly=temperature_2m,relative_humidity_2m,precipitation,snowfall&timezone=auto',
        'hava': f'https://air-quality-api.open-meteo.com/v1/air-quality?{ll}&current=pm10,pm2_5,dust',
    }, f'https://api.open-meteo.com/v1/forecast?{ll}&daily=weather_code&timezone=auto&forecast_days=7'

T0 = time.time()
out = open(sys.argv[1], 'w')
def log(s):
    out.write(s + '\n'); out.flush(); print(s, flush=True)

def get(name, url, ua=None):
    cmd = ['curl', '-s', '--compressed', '--max-time', '40', '-D', '-', '-o', '/tmp/body_' + name.replace(' ', '_'),
           '-w', '\n@@ %{http_code} %{size_download} %{time_starttransfer} %{time_total}']
    if ua: cmd += ['-A', ua]
    t = time.time()
    r = subprocess.run(cmd + [url], capture_output=True, text=True)
    lines = r.stdout.strip().split('\n')
    meta = lines[-1].split() if lines and lines[-1].startswith('@@') else ['@@', 'ERR', '0', '0', f'{time.time()-t:.2f}']
    hdr = [h for h in lines[:-1] if h.lower().startswith(('x-ratelimit', 'retry-after', 'server:', 'via:', 'cf-'))]
    code = meta[1] if r.returncode == 0 else f'{meta[1]} curl{r.returncode}'
    s = f'{time.time()-T0:6.1f}s {name:22s} http {code:9s} {int(float(meta[2]))//1024:4d} KB ilk {float(meta[3]):5.2f}s top {float(meta[4]):5.2f}s'
    if hdr: s += ' | ' + ' ; '.join(h.strip() for h in hdr)
    if meta[1] not in ('200',):
        try: s += ' | govde: ' + open('/tmp/body_' + name.replace(' ', '_'), errors='replace').read(200)
        except Exception: pass
    log(s)

log('== Canli test sirasi (curl, varsayilan UA) ==')
for la, lo, nm in LL:
    u, raw = urls(la, lo)
    with cf.ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda kv: get(f'{nm[:10]} {kv[0]}', kv[1]), u.items()))
    get(f'{nm[:10]} ham', raw)
log('== Ayni sira, Dart kullanici adiyla (UA: Dart/3.9 (dart:io)) ==')
for la, lo, nm in LL[:6]:
    u, raw = urls(la, lo)
    with cf.ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda kv: get(f'D {nm[:8]} {kv[0]}', kv[1], 'Dart/3.9 (dart:io)'), u.items()))
    get(f'D {nm[:8]} ham', raw, 'Dart/3.9 (dart:io)')
log(f'toplam {time.time()-T0:.1f}s')
