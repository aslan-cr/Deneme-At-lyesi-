// SkyNav: Open-Meteo isteklerini uygulamanın kullandığı dart:io HttpClient ile tekrarlar (canlı testteki sırayla).
// Her isteğin süresi, durumu ve bağlanılan IP (IPv4/IPv6) yazılır. Amaç: canlı testteki takılmaların nedeni.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

final t0 = DateTime.now();
final out = StringBuffer();
void log(String s) { out.writeln(s); stdout.writeln(s); }
String el() => (DateTime.now().difference(t0).inMilliseconds / 1000).toStringAsFixed(1).padLeft(6);

Future<void> get(HttpClient c, String name, String url) async {
  final sw = Stopwatch()..start();
  try {
    final rq = await c.getUrl(Uri.parse(url)).timeout(const Duration(seconds: 40));
    rq.headers.set('Accept', 'application/json');
    final rs = await rq.close().timeout(const Duration(seconds: 40));
    final ttfb = sw.elapsedMilliseconds;
    final body = await rs.fold<int>(0, (a, b) => a + b.length).timeout(const Duration(seconds: 40));
    final ip = rs.connectionInfo?.remoteAddress;
    log('${el()}s ${name.padRight(22)} http ${rs.statusCode} ${(body / 1024).toStringAsFixed(0).padLeft(4)} KB ilk ${(ttfb / 1000).toStringAsFixed(2)}s top ${(sw.elapsedMilliseconds / 1000).toStringAsFixed(2)}s ip ${ip?.address} (${ip?.type.name})'
        '${rs.headers.value('x-ratelimit-remaining') == null ? '' : ' kalan ${rs.headers.value('x-ratelimit-remaining')}'}');
  } catch (e) {
    log('${el()}s ${name.padRight(22)} HATA ${(sw.elapsedMilliseconds / 1000).toStringAsFixed(2)}s: ${'$e'.split('\n').first}');
  }
}

Future<void> main(List<String> args) async {
  for (final h in ['api.open-meteo.com', 'ensemble-api.open-meteo.com', 'air-quality-api.open-meteo.com']) {
    try {
      final a = await InternetAddress.lookup(h);
      log('DNS $h: ${a.map((x) => '${x.address}(${x.type.name})').join(', ')}');
    } catch (e) { log('DNS $h: HATA $e'); }
  }
  const ll = [(37.5753, 36.9228, 'Kahramanmaras'), (41.0082, 28.9784, 'Istanbul'), (39.9334, 32.8597, 'Ankara'),
      (38.4237, 27.1428, 'Izmir'), (39.9043, 41.2679, 'Erzurum'), (37.5753, 36.9228, 'KM merkez'), (37.53812, 36.95547, 'Havaalani'),
      (37.38648, 36.84742, 'Turkoglu'), (37.57502, 36.35525, 'Andirin'), (38.20223, 37.1903, 'Elbistan'), (38.24385, 36.91529, 'Afsin'),
      (38.02131, 36.49456, 'Goksun'), (37.64449, 37.04049, 'Yedikuyular')];
  final pl = [for (final l in [1000, 925, 850, 700, 500, 300]) 'temperature_${l}hPa,relative_humidity_${l}hPa,wind_speed_${l}hPa,geopotential_height_${l}hPa'].join(',');
  const cur = 'temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,snowfall,weather_code,cloud_cover,pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m';
  final hr = 'temperature_2m,relative_humidity_2m,precipitation,snowfall,weather_code,pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m,cloud_cover,cloud_cover_high,visibility,cape,uv_index,freezing_level_height,snow_depth,precipitation_probability,soil_temperature_0cm,soil_temperature_6cm,soil_temperature_18cm,soil_temperature_54cm,$pl';
  const dy = 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,snowfall_sum,wind_speed_10m_max,sunrise,sunset,precipitation_probability_max';
  for (final closeEach in [false, true]) {
  log(closeEach
      ? '== B: her yerden sonra istemci kapatılır (bekleyen bağlantı kalmaz) =='
      : '== A: canlı testteki gibi her yer için yeni istemci, kapatılmaz (boşta bağlantılar 15 sn açık kalır) ==');
  for (final (la, lo, nm) in ll) {
    final q = 'latitude=${la.toStringAsFixed(4)}&longitude=${lo.toStringAsFixed(4)}';
    final c = HttpClient(); // uygulama gibi: her "fetch" yeni istemci
    final n = nm.length > 10 ? nm.substring(0, 10) : nm;
    await Future.wait([
      get(c, '$n ana', 'https://api.open-meteo.com/v1/forecast?$q&current=$cur&minutely_15=precipitation,snowfall&hourly=$hr&daily=$dy&past_days=3&wind_speed_unit=ms&timezone=auto'),
      get(c, '$n modeller', 'https://api.open-meteo.com/v1/forecast?$q&models=ecmwf_ifs025,gfs_seamless,icon_seamless,gem_seamless,ukmo_seamless,meteofrance_seamless&hourly=temperature_2m,relative_humidity_2m,precipitation,snowfall&daily=temperature_2m_max,temperature_2m_min&past_days=1&timezone=auto'),
      get(c, '$n ensemble', 'https://ensemble-api.open-meteo.com/v1/ensemble?$q&models=gfs_seamless,icon_seamless,ecmwf_ifs025&hourly=temperature_2m,relative_humidity_2m,precipitation,snowfall&timezone=auto'),
      get(c, '$n hava', 'https://air-quality-api.open-meteo.com/v1/air-quality?$q&current=pm10,pm2_5,dust'),
    ]);
    final r = HttpClient(); // canlı testteki ham istek gibi: ayrı istemci
    await get(r, '$n ham', 'https://api.open-meteo.com/v1/forecast?$q&daily=weather_code&timezone=auto&forecast_days=7');
    r.close();
    if (closeEach) c.close();
  }
  if (!closeEach) { log('-- 70 sn bekleniyor (dakikalık sınır ve boşta bağlantılar sıfırlansın) --'); await Future<void>.delayed(const Duration(seconds: 70)); }
  }
  log('toplam ${el()}s');
  File(args.first).writeAsStringSync(out.toString());
  exit(0);
}
