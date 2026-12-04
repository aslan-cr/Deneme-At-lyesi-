# SkyNav yer verisi toplayıcı (GitHub Actions'ta çalışır; uygulama içinde değil).
# Kaynaklar: OpenStreetMap (Overpass, ODbL), GeoNames (CC BY 4.0), Wikipedia/Wikidata (CC BY-SA / CC0),
# yükseklikler: Open-Meteo Elevation API (Copernicus DEM 90 m).
# Çıktı: skynav_places/ altında ham ama sıkıştırılmış JSON + ozet.txt (seçim ve temizlik depoda yapılır).
import io, json, os, re, socket, sys, time, urllib.parse, urllib.request, zipfile

_gai = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, family=0, type=0, proto=0, flags=0: _gai(host, port, socket.AF_INET, type, proto, flags)

OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
UA = {'User-Agent': 'SkyNav-data-collector/1.0 (weather app; github actions)'}
LOG = open(os.path.join(OUT, 'ozet_' + (sys.argv[2] if len(sys.argv) > 2 else 'all') + '.txt'), 'w', encoding='utf-8')


def log(*a):
    s = ' '.join(str(x) for x in a)
    print(s, flush=True)
    LOG.write(s + '\n'); LOG.flush()


def http(url, data=None, timeout=300, tries=3, headers=None):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa
            last = e
            log('  tekrar', i + 1, url[:90], e)
            time.sleep(15 * (i + 1))
    raise last


MIRRORS = ['https://overpass-api.de/api/interpreter', 'https://overpass.private.coffee/api/interpreter',
           'https://maps.mail.ru/osm/tools/overpass/api/interpreter', 'https://overpass.kumi.systems/api/interpreter']


def overpass(q, name):
    for m in MIRRORS:
        try:
            t0 = time.time()
            raw = http(m, data=urllib.parse.urlencode({'data': q}).encode(), timeout=700, tries=1)
            try:
                j = json.loads(raw)
            except ValueError:
                log(f'{name}: {m} JSON değil: {raw[:300]!r}'); continue
            rem = j.get('remark') or ''
            if 'error' in rem.lower() or 'timed out' in rem.lower():
                log(f'{name}: {m} uyarı: {rem[:200]}'); continue
            log(f'{name}: {m} {len(j.get("elements", []))} öğe, {time.time() - t0:.0f} sn')
            return j
        except Exception as e:  # noqa
            log(f'{name}: {m} hata {e}')
    raise RuntimeError(name + ' başarısız')


KEEP = ('name', 'name:tr', 'alt_name', 'old_name', 'official_name', 'loc_name', 'short_name', 'place', 'natural', 'ele',
        'tourism', 'leisure', 'historic', 'landuse', 'water', 'waterway', 'boundary', 'admin_level', 'population',
        'wikipedia', 'wikidata', 'sport', 'aerialway', 'piste:type', 'piste:difficulty', 'site', 'mountain_pass',
        'aeroway', 'protect_class', 'amenity', 'building', 'is_in', 'addr:district', 'addr:city', 'operator', 'ISO3166-2',
        'name:en', 'description')


def slim(e, geom=False):
    t = e.get('tags', {})
    o = {'t': e['type'][0], 'id': e['id'], 'tags': {k: v for k, v in t.items() if k in KEEP}}
    if 'lat' in e:
        o['lat'], o['lon'] = e['lat'], e['lon']
    elif 'center' in e:
        o['lat'], o['lon'] = e['center']['lat'], e['center']['lon']
    if geom and 'geometry' in e:
        g = [p for p in e['geometry'] if p]
        if g:
            o['a'] = [g[0]['lat'], g[0]['lon']]
            o['b'] = [g[-1]['lat'], g[-1]['lon']]
            o['lat'] = o.get('lat', sum(p['lat'] for p in g) / len(g))
            o['lon'] = o.get('lon', sum(p['lon'] for p in g) / len(g))
    return o


def dem(points):
    """[(lat, lon)] -> [m] (Open-Meteo, 100'lük parçalar)."""
    out = []
    for i in range(0, len(points), 100):
        part = points[i:i + 100]
        u = 'https://api.open-meteo.com/v1/elevation?' + urllib.parse.urlencode({
            'latitude': ','.join(f'{p[0]:.5f}' for p in part), 'longitude': ','.join(f'{p[1]:.5f}' for p in part)})
        try:
            out += json.loads(http(u, timeout=60))['elevation']
        except Exception as e:  # noqa
            log('dem hata', e); out += [None] * len(part)
        time.sleep(.4)
    return out


def save(name, obj):
    with open(os.path.join(OUT, name), 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    log('yazıldı', name, os.path.getsize(os.path.join(OUT, name)) // 1024, 'KB')


SKI_NAME = '[Kk]ayak [Mm]erkez|[Kk]ayak [Tt]esis|[Kk]ış [Ss]por|[Kk]ayak [Pp]ist|[Ss]ki [Cc]ent|[Ss]ki [Rr]esort|[Kk]ayak [Ee]vi|[Kk]ayak [Kk]ul|[Kk]ayak [Aa]lan|[Kk]ayak [Ss]ahas'
SKI_SEL = f'''
  nwr(area.A)["landuse"="winter_sports"];
  nwr(area.A)["sport"~"ski|snowboard"];
  rel(area.A)["site"="piste"];
  nwr(area.A)["name"~"{SKI_NAME}"];
'''
LIFT_SEL = 'way(area.A)["aerialway"]["aerialway"!~"^(goods|pylon|station|zip_line|explosive|canopy)$"];'
PISTE_SEL = 'way(area.A)["piste:type"];'


def ski():
    bb = '[bbox:35.7,25.5,42.3,45.0]'
    parts = [
        ('kayak alanları', f'''[out:json][timeout:600]{bb};
(nwr["landuse"="winter_sports"]; nwr["sport"~"ski|snowboard"]; rel["site"="piste"];
 nwr["tourism"]["name"~"[Kk]ayak|[Ss]ki "]; nwr["leisure"]["name"~"[Kk]ayak|[Ss]ki "]; nwr["landuse"]["name"~"[Kk]ayak [Mm]erkez"];);
out center tags;'''),
        ('liftler', f'''[out:json][timeout:600]{bb};
way["aerialway"]["aerialway"!~"^(goods|pylon|station|zip_line|explosive|canopy)$"];
out geom tags;'''),
        ('pistler', f'''[out:json][timeout:600]{bb};
way["piste:type"];
out geom tags;'''),
    ]
    elements = []
    for name, q in parts:
        elements += overpass(q, name)['elements']
    j = {'elements': elements}
    feats = []
    for e in j['elements']:
        geom = 'aerialway' in e.get('tags', {}) or 'piste:type' in e.get('tags', {})
        feats.append(slim(e, geom=geom))
    # il ataması: adlı alanlar ve liftler için is_in (merkez noktası hangi ilde)
    il_of = {}
    need = [f for f in feats if 'lat' in f and ('piste:type' not in f['tags'] or 'aerialway' in f['tags'])]
    for i in range(0, len(need), 150):
        part = need[i:i + 150]
        q2 = '[out:json][timeout:600];\n' + '\n'.join(
            f'make m ref="{f["t"]}{f["id"]}"; out; is_in({f["lat"]:.6f},{f["lon"]:.6f})->.a; area.a["boundary"="administrative"]["admin_level"="4"]; out tags;'
            for f in part)
        try:
            j2 = overpass(q2, f'kayak il ataması {i}')
            ref = None
            for e in j2['elements']:
                if e['type'] == 'm':
                    ref = e['tags']['ref']
                elif e['type'] == 'area' and str(e.get('tags', {}).get('ISO3166-2', '')).startswith('TR-'):
                    il_of[ref] = e['tags'].get('name')
        except Exception as ex:  # noqa
            log('il ataması yapılamadı', ex)
    for f in feats:
        f['il'] = il_of.get(f"{f['t']}{f['id']}")
    # yükseklik: merkez + uç noktalar
    pts, idx = [], []
    for k, f in enumerate(feats):
        for key in ('a', 'b'):
            if key in f:
                pts.append(tuple(f[key])); idx.append((k, key))
        if 'lat' in f:
            pts.append((f['lat'], f['lon'])); idx.append((k, 'c'))
    els = dem(pts)
    for (k, key), v in zip(idx, els):
        feats[k]['dem_' + key] = v
    save('ski_osm.json', feats)
    n = {}
    for f in feats:
        kind = 'lift' if 'aerialway' in f['tags'] else 'piste' if 'piste:type' in f['tags'] else 'alan'
        n[kind] = n.get(kind, 0) + 1
    log('kayak öğeleri', n)
    for f in feats:
        if 'aerialway' not in f['tags'] and 'piste:type' not in f['tags']:
            log('  ALAN', f.get('il'), '|', f['tags'].get('name'), '|', {k: v for k, v in f['tags'].items() if k != 'name'}, f.get('lat'), f.get('lon'))


KM_DISTRICTS = 'Afşin|Andırın|Çağlayancerit|Dulkadiroğlu|Ekinözü|Elbistan|Göksun|Nurhak|Onikişubat|Pazarcık|Türkoğlu'
KM_SEL = '''
    nwr(area.A)["place"]["name"];
    rel(area.A)["boundary"="administrative"]["admin_level"~"^(7|8|9|10)$"]["name"];
    nwr(area.A)["natural"]["name"];
    nwr(area.A)["waterway"~"^(waterfall|dam|weir|rapids)$"]["name"];
    nwr(area.A)["water"]["name"];
    nwr(area.A)["landuse"~"^(reservoir|basin|winter_sports|forest|meadow|recreation_ground)$"]["name"];
    nwr(area.A)["leisure"~"^(park|nature_reserve|picnic_site|garden|stadium|recreation_ground|marina|beach_resort|sports_centre)$"]["name"];
    nwr(area.A)["tourism"~"^(attraction|viewpoint|picnic_site|camp_site|museum|zoo|theme_park|alpine_hut|wilderness_hut|caravan_site)$"]["name"];
    nwr(area.A)["historic"]["name"];
    nwr(area.A)["boundary"~"^(protected_area|national_park)$"]["name"];
    nwr(area.A)["mountain_pass"="yes"]["name"];
    nwr(area.A)["aeroway"="aerodrome"]["name"];
    nwr(area.A)["aerialway"];
    nwr(area.A)["piste:type"];
    nwr(area.A)["sport"~"ski"];
'''


def km():
    q = f'''[out:json][timeout:900];
area["name"="Kahramanmaraş"]["admin_level"="4"]["boundary"="administrative"]->.il;
rel(area.il)["boundary"="administrative"]["admin_level"="6"]["name"~"^({KM_DISTRICTS})$"]->.ds;
foreach.ds->.r(
  .r out tags;
  .r map_to_area->.A;
  ({KM_SEL});
  out center tags;
);'''
    j = overpass(q, 'Kahramanmaraş')
    dists = set(KM_DISTRICTS.split('|'))
    cur, seen, feats = None, {}, []
    for e in j['elements']:
        t = e.get('tags', {})
        if e['type'] == 'relation' and t.get('admin_level') == '6' and t.get('name') in dists and t.get('boundary') == 'administrative':
            cur = t['name']; log('  ilçe', cur); continue
        key = f"{e['type'][0]}{e['id']}"
        if key in seen:
            seen[key]['ilce2'] = seen[key].get('ilce2', []) + [cur]
            continue
        f = slim(e)
        f['ilce'] = cur
        seen[key] = f
        feats.append(f)
    # birden çok ilçede görünenler: merkez noktasının bulunduğu ilçe (is_in)
    amb = [f for f in feats if f.get('ilce2') and 'lat' in f]
    log('belirsiz ilçe', len(amb))
    if amb:
        parts = []
        for f in amb:
            parts.append(f'make m ref="{f["t"]}{f["id"]}"; out; is_in({f["lat"]:.6f},{f["lon"]:.6f})->.a; area.a["boundary"="administrative"]["admin_level"="6"]; out tags;')
        try:
            j3 = overpass('[out:json][timeout:600];\n' + '\n'.join(parts), 'ilçe netleştirme')
            ref = None
            res = {}
            for e in j3['elements']:
                if e['type'] == 'm':
                    ref = e['tags']['ref']
                elif e['type'] == 'area' and e.get('tags', {}).get('name') in dists:
                    res[ref] = e['tags']['name']
            for f in amb:
                r = res.get(f"{f['t']}{f['id']}")
                if r:
                    f['ilce'] = r
        except Exception as ex:  # noqa
            log('netleştirme yapılamadı', ex)
    els = dem([(f['lat'], f['lon']) for f in feats if 'lat' in f])
    it = iter(els)
    for f in feats:
        if 'lat' in f:
            f['dem'] = next(it)
    save('km_osm.json', feats)
    cnt = {}
    for f in feats:
        t = f['tags']
        k = ('place=' + t['place']) if 'place' in t else ('natural=' + t['natural']) if 'natural' in t else \
            ('tourism=' + t['tourism']) if 'tourism' in t else ('historic=' + t['historic']) if 'historic' in t else \
            ('leisure=' + t['leisure']) if 'leisure' in t else ('admin=' + t['admin_level']) if 'admin_level' in t else 'diğer'
        cnt[k] = cnt.get(k, 0) + 1
    log('KM sayılar', json.dumps(dict(sorted(cnt.items(), key=lambda x: -x[1])), ensure_ascii=False))
    byd = {}
    for f in feats:
        byd[f['ilce']] = byd.get(f['ilce'], 0) + 1
    log('KM ilçe başına', byd)


def geonames():
    raw = http('https://download.geonames.org/export/dump/TR.zip', timeout=300)
    z = zipfile.ZipFile(io.BytesIO(raw))
    rows = z.read('TR.txt').decode('utf-8').splitlines()
    a1 = http('https://download.geonames.org/export/dump/admin1CodesASCII.txt', timeout=120).decode('utf-8')
    a2 = http('https://download.geonames.org/export/dump/admin2Codes.txt', timeout=300).decode('utf-8')
    a1n = {l.split('\t')[0]: l.split('\t')[1] for l in a1.splitlines() if l.startswith('TR.')}
    a2n = {l.split('\t')[0]: l.split('\t')[1] for l in a2.splitlines() if l.startswith('TR.')}
    km_code = [k for k, v in a1n.items() if 'Kahramanmara' in v]
    log('geonames TR satır', len(rows), 'KM kodu', km_code)
    km_rows, ski_rows = [], []
    for l in rows:
        c = l.split('\t')
        if len(c) < 19:
            continue
        rec = {'gid': int(c[0]), 'name': c[1], 'alt': c[3][:300], 'lat': float(c[4]), 'lon': float(c[5]), 'fc': c[6], 'code': c[7],
               'a1': a1n.get('TR.' + c[10], c[10]), 'a2': a2n.get(f'TR.{c[10]}.{c[11]}', c[11]), 'pop': int(c[14] or 0),
               'ele': c[15], 'dem': c[16]}
        if km_code and 'TR.' + c[10] in km_code:
            km_rows.append(rec)
        if re.search(r'kayak|ski\b|ski |kış spor', (c[1] + ' ' + c[3]).lower()) or c[7] in ('RSRT', 'RSRTS'):
            ski_rows.append(rec)
    save('km_geonames.json', km_rows)
    save('tr_geonames_kayak.json', ski_rows)
    cnt = {}
    for r in km_rows:
        cnt[r['fc'] + '.' + r['code']] = cnt.get(r['fc'] + '.' + r['code'], 0) + 1
    log('geonames KM kodlar', json.dumps(dict(sorted(cnt.items(), key=lambda x: -x[1])), ensure_ascii=False))


def wiki():
    api = 'https://tr.wikipedia.org/w/api.php?'
    out = {}
    j = json.loads(http(api + urllib.parse.urlencode({
        'action': 'query', 'format': 'json', 'generator': 'categorymembers', 'gcmtitle': "Kategori:Türkiye'deki kış sporları merkezleri",
        'gcmlimit': '200', 'prop': 'coordinates|revisions', 'rvprop': 'content', 'rvslots': 'main', 'rvsection': '0'})))
    for p in j.get('query', {}).get('pages', {}).values():
        txt = (p.get('revisions') or [{}])[0].get('slots', {}).get('main', {}).get('*', '')
        out[p['title']] = {'coords': p.get('coordinates'), 'text': txt[:6000]}
    save('wiki_tr_kis_sporlari.json', out)
    # İlçe maddeleri (mahalle listeleri)
    ilce = {}
    for d in KM_DISTRICTS.split('|'):
        for title in (d, d + ', Kahramanmaraş'):
            try:
                jj = json.loads(http(api + urllib.parse.urlencode({'action': 'parse', 'format': 'json', 'page': title, 'prop': 'wikitext', 'redirects': '1'}), tries=1))
                if 'parse' in jj:
                    ilce[d] = {'title': jj['parse']['title'], 'text': jj['parse']['wikitext']['*']}
                    break
            except Exception as e:  # noqa
                log('wiki ilçe', title, e)
        time.sleep(1)
    save('wiki_tr_ilceler.json', ilce)
    log('wiki ilçe maddeleri', {k: (v['title'], len(v['text'])) for k, v in ilce.items()})
    # İngilizce liste (Türkiye bölümü)
    try:
        jj = json.loads(http('https://en.wikipedia.org/w/api.php?' + urllib.parse.urlencode({
            'action': 'parse', 'format': 'json', 'page': 'List of ski areas and resorts in Asia', 'prop': 'wikitext'})))
        t = jj['parse']['wikitext']['*']
        m = re.search(r'==\s*Turkey\s*==(.*?)(\n==[^=])', t, re.S)
        with open(os.path.join(OUT, 'wiki_en_turkey.txt'), 'w', encoding='utf-8') as f:
            f.write(m.group(1) if m else t[:20000])
        log('en liste', len(m.group(1)) if m else 'Turkey bölümü yok')
    except Exception as e:  # noqa
        log('en liste hata', e)


def wikidata():
    q = '''SELECT ?item ?itemLabel ?coord ?ele ?admLabel ?trwiki WHERE {
  { ?item wdt:P31/wdt:P279* wd:Q130003 } UNION { ?item wdt:P31/wdt:P279* wd:Q2292343 }
  ?item wdt:P17 wd:Q43.
  OPTIONAL { ?item wdt:P625 ?coord }
  OPTIONAL { ?item wdt:P2044 ?ele }
  OPTIONAL { ?item wdt:P131 ?adm }
  OPTIONAL { ?trwiki schema:about ?item; schema:isPartOf <https://tr.wikipedia.org/> }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "tr,en". }
}'''
    q2 = '''SELECT ?item ?itemLabel ?coord ?ele ?typeLabel WHERE {
  ?prov wdt:P31 wd:Q48336; rdfs:label "Kahramanmaraş Province"@en.
  ?item wdt:P131+ ?prov; wdt:P31 ?type.
  VALUES ?type { wd:Q8502 wd:Q207326 wd:Q46831 wd:Q54050 wd:Q23397 wd:Q131681 wd:Q35509 wd:Q34038 wd:Q1286517 wd:Q12323 wd:Q130003 wd:Q75520 wd:Q194408 }
  OPTIONAL { ?item wdt:P625 ?coord }
  OPTIONAL { ?item wdt:P2044 ?ele }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "tr,en". }
}'''
    for name, qq in (('wd_tr_kayak.json', q), ('wd_km_dogal.json', q2)):
        try:
            raw = http('https://query.wikidata.org/sparql?' + urllib.parse.urlencode({'query': qq, 'format': 'json'}),
                       headers={'Accept': 'application/sparql-results+json'}, timeout=120)
            b = json.loads(raw)['results']['bindings']
            rows = [{k: v['value'] for k, v in r.items()} for r in b]
            save(name, rows)
            log(name, len(rows))
        except Exception as e:  # noqa
            log(name, 'hata', e)


def extra2():
    """Mahalle listesini tamamlamak için: Wikidata (Kahramanmaraş'taki koordinatlı her öğe), PTT posta kodu listesi
    (resmi mahalle adları), Vikipedi ilçe maddeleri ve kategorileri."""
    q = '''SELECT ?item ?itemLabel ?coord ?ele ?pop ?admLabel (GROUP_CONCAT(DISTINCT ?tl; separator="|") AS ?types) WHERE {
  ?prov wdt:P300 "TR-46" .
  ?item wdt:P131+ ?prov ; wdt:P625 ?coord .
  OPTIONAL { ?item wdt:P2044 ?ele }
  OPTIONAL { ?item wdt:P1082 ?pop }
  OPTIONAL { ?item wdt:P131 ?adm }
  OPTIONAL { ?item wdt:P31 ?t . ?t rdfs:label ?tl . FILTER(LANG(?tl) = "en") }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "tr,en". ?item rdfs:label ?itemLabel . ?adm rdfs:label ?admLabel . }
} GROUP BY ?item ?itemLabel ?coord ?ele ?pop ?admLabel'''
    for attempt in range(4):
        time.sleep(65)
        try:
            raw = http('https://query.wikidata.org/sparql?' + urllib.parse.urlencode({'query': q, 'format': 'json'}),
                       headers={'Accept': 'application/sparql-results+json'}, timeout=300, tries=1)
            b = json.loads(raw)['results']['bindings']
            save('wd_km_hepsi.json', [{k: v['value'] for k, v in r.items()} for r in b])
            log('wikidata KM öğe', len(b))
            break
        except Exception as e:  # noqa
            log('wikidata KM hata', e)
    # PTT posta kodu listesi (resmi il/ilçe/mahalle adları)
    for u in ('https://postakodu.ptt.gov.tr/Dosyalar/pk_list.zip', 'https://postakodu.ptt.gov.tr/Dosyalar/pk_list.xlsx'):
        try:
            raw = http(u, timeout=120, tries=2)
            name = 'ptt_' + u.rsplit('/', 1)[1]
            open(os.path.join(OUT, name), 'wb').write(raw)
            log('PTT indirildi', u, len(raw))
            break
        except Exception as e:  # noqa
            log('PTT hata', u, e)
    api = 'https://tr.wikipedia.org/w/api.php?'
    out = {}
    for d in KM_DISTRICTS.split('|'):
        time.sleep(3)
        try:
            j = json.loads(http(api + urllib.parse.urlencode({'action': 'query', 'format': 'json', 'list': 'allcategories',
                                                               'acprefix': d, 'aclimit': '100'}), tries=2))
            cats = [c['*'] for c in j['query']['allcategories']]
            out[d] = {'cats': cats, 'members': {}}
            for c in cats:
                if not re.search(r'mahalle|köy|yerleşim', c, re.I):
                    continue
                time.sleep(3)
                jj = json.loads(http(api + urllib.parse.urlencode({'action': 'query', 'format': 'json', 'generator': 'categorymembers',
                    'gcmtitle': 'Kategori:' + c, 'gcmlimit': '500', 'prop': 'coordinates', 'colimit': '500'}), tries=2))
                out[d]['members'][c] = [{'title': p['title'], 'coords': p.get('coordinates')} for p in jj.get('query', {}).get('pages', {}).values()]
        except Exception as e:  # noqa
            log('wiki kategori', d, e)
    save('wiki_km_kategoriler.json', out)
    log('wiki kategoriler', {d: (len(v['cats']), {c: len(m) for c, m in v['members'].items()}) for d, v in out.items()})
    for title in ('Pazarcık', 'Pazarcık, Kahramanmaraş'):
        time.sleep(5)
        try:
            jj = json.loads(http(api + urllib.parse.urlencode({'action': 'parse', 'format': 'json', 'page': title, 'prop': 'wikitext', 'redirects': '1'}), tries=2))
            if 'parse' in jj:
                save('wiki_pazarcik.json', {'title': jj['parse']['title'], 'text': jj['parse']['wikitext']['*']})
                break
        except Exception as e:  # noqa
            log('wiki Pazarcık', e)


def dem2(points):
    """Yavaş ve yedekli yükseklik: önce Open-Meteo (Copernicus DEM), olmazsa OpenTopoData (SRTM 30 m)."""
    out = []
    for i in range(0, len(points), 50):
        part = points[i:i + 50]
        vals = None
        u = 'https://api.open-meteo.com/v1/elevation?' + urllib.parse.urlencode({
            'latitude': ','.join(f'{p[0]:.5f}' for p in part), 'longitude': ','.join(f'{p[1]:.5f}' for p in part)})
        try:
            vals = [(v, 'cop90') for v in json.loads(http(u, timeout=60, tries=2))['elevation']]
        except Exception as e:  # noqa
            log('open-meteo dem hata', e)
        if vals is None:
            u = 'https://api.opentopodata.org/v1/srtm30m?locations=' + urllib.parse.quote('|'.join(f'{p[0]:.5f},{p[1]:.5f}' for p in part))
            try:
                vals = [(r['elevation'], 'srtm30') for r in json.loads(http(u, timeout=60, tries=3))['results']]
            except Exception as e:  # noqa
                log('opentopodata hata', e); vals = [(None, None)] * len(part)
        out += vals
        time.sleep(8)
    return out


def ski2():
    """Adı belirsiz kayak kümelerinin çevresindeki adlar, Türkiye'de adı kayak merkezi geçen her şey, eksik yükseklikler."""
    inp = json.load(open('skynav_places/ski2_input.json', encoding='utf-8'))
    pts = inp['dem']
    vals = dem2([(p[0], p[1]) for p in pts])
    save('ski2_dem.json', [[p[2], v[0], v[1]] for p, v in zip(pts, vals)])
    log('dem', sum(1 for v in vals if v[0] is not None), '/', len(vals))
    q = '[out:json][timeout:600];\n' + '\n'.join(
        f'make m ref="{lab}"; out; nwr(around:3500,{lat},{lon})["name"][!"highway"][!"building"]; out center tags;'
        for lat, lon, lab in inp['around'])
    try:
        j = overpass(q, 'küme çevresi')
    except Exception as e:  # noqa
        log('küme çevresi hata', e); j = {'elements': []}
    near, cur = {}, None
    for e in j['elements']:
        if e['type'] == 'm':
            cur = e['tags']['ref']; near[cur] = []
        elif cur is not None:
            near[cur].append(slim(e))
    save('ski2_cevre.json', near)
    for k, v in near.items():
        log('ÇEVRE', k, ' | '.join(sorted({(x['tags'].get('name') or '') + '(' + ','.join(f'{a}={b}' for a, b in x['tags'].items() if a in ('place', 'natural', 'landuse', 'leisure', 'tourism', 'sport', 'aerialway')) + ')' for x in v}))[:1500])
    rx = ('[Kk]ayak [Mm]erkez|[Kk]ayak [Tt]esis|[Kk]ış [Ss]por|[Ss]ki [Cc]ent|[Ss]ki [Rr]esort|[Kk]ayak [Pp]ist|[Kk]ayak [Aa]lan|'
          'Hazarbaba|Hazar Baba|Çambaşı|Keltepe|Hesarek|Haserek|Sakaltutan|Kop Dağı|Bayburt Kop')
    try:
        j = overpass(f'[out:json][timeout:900][bbox:35.8,25.6,42.2,44.9];(nwr["name"~"{rx}"]; nwr["name:en"~"[Ss]ki ([Cc]ent|[Rr]esort)"];); out center tags;', 'ad araması')
    except Exception as e:  # noqa
        log('ad araması hata', e); j = {'elements': []}
    found = [slim(e) for e in j['elements']]
    save('ski2_adlar.json', found)
    for x in found:
        log('AD', x['tags'].get('name'), {k: v for k, v in x['tags'].items() if k in ('place', 'natural', 'landuse', 'leisure', 'tourism', 'sport', 'amenity', 'highway', 'ele')}, x.get('lat'), x.get('lon'))


PARTS = {'ski': (ski,), 'km': (km,), 'extra': (geonames, wiki, wikidata), 'extra2': (extra2,), 'ski2': (ski2,), 'all': (ski, km, geonames, wiki, wikidata)}
for step in PARTS[sys.argv[2] if len(sys.argv) > 2 else 'all']:
    try:
        step()
    except Exception as e:  # noqa
        log('ADIM HATASI', step.__name__, repr(e))
LOG.close()
