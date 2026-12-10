# Open-Meteo kullanım koşulları/fiyat/ensemble belgelerinden istek sınırı ve sayım kurallarıyla ilgili cümleleri çıkarır.
import html.parser, re, sys, urllib.request
class P(html.parser.HTMLParser):
    def __init__(s): super().__init__(); s.t = []; s.skip = 0
    def handle_starttag(s, tag, a):
        if tag in ('script', 'style'): s.skip += 1
    def handle_endtag(s, tag):
        if tag in ('script', 'style') and s.skip: s.skip -= 1
    def handle_data(s, d):
        if not s.skip and d.strip(): s.t.append(' '.join(d.split()))
out = open(sys.argv[1], 'w')
KEY = re.compile(r'(api call|limit|weight|ensemble member|member|429|exceed|per minute|per hour|per day|per month|fraction|counted|count as|variables|IP)', re.I)
for u in ['https://open-meteo.com/en/terms', 'https://open-meteo.com/en/pricing', 'https://open-meteo.com/en/docs/ensemble-api', 'https://open-meteo.com/en/features']:
    try:
        h = urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=30).read().decode('utf-8', 'replace')
        p = P(); p.feed(h)
        hits = [x for x in p.t if KEY.search(x) and len(x) > 25]
        out.write(f'===== {u} ({len(p.t)} parca, {len(hits)} ilgili) =====\n')
        for x in dict.fromkeys(hits): out.write('- ' + x[:600] + '\n')
    except Exception as e:
        out.write(f'===== {u}: HATA {e}\n')
