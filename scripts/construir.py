import asyncio, glob, os, re
import xml.etree.ElementTree as ET
import aiohttp

URLS_FUENTE = [
    "https://iptv-org.github.io/iptv/countries/mx.m3u",
]
SITIOS_EPG = ["mi.tv", "gatotv.com"]
BASE_URL_PAGES = os.environ.get("BASE_URL_PAGES", "")

def parsear_m3u(texto):
    canales, bloque = [], []
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#EXTM3U"):
            continue
        if linea.startswith("#"):
            bloque.append(linea)
        else:
            extinf = next((l for l in bloque if l.startswith("#EXTINF")), "#EXTINF:-1,Canal")
            tvg_id = re.search(r'tvg-id="([^"]*)"', extinf)
            headers = {"User-Agent": "Mozilla/5.0"}
            for aux in bloque:
                if aux.startswith("#EXTVLCOPT:http-user-agent="):
                    headers["User-Agent"] = aux.split("=", 1)[1].strip()
                elif aux.startswith("#EXTVLCOPT:http-referrer="):
                    headers["Referer"] = aux.split("=", 1)[1].strip()
            canales.append({
                "tvg_id": tvg_id.group(1) if tvg_id else "",
                "bloque": bloque,
                "url": linea,
                "headers": headers,
            })
            bloque = []
    return canales

async def probar(session, sem, c):
    async with sem:
        try:
            async with session.get(c["url"], headers=c["headers"], allow_redirects=True) as r:
                # Conserva también 403/451 en lista aparte o márcalos según tu preferencia
                if r.status >= 400:
                    return (c, "GEO" if r.status in (403, 451) else "DEAD")
                muestra = (await r.content.read(256)).decode("utf-8", errors="ignore").lstrip()
                ctype = r.headers.get("Content-Type", "").lower()
                if muestra.startswith("#EXTM3U") or any(k in ctype for k in ("mpegurl", "video", "audio", "mp2t", "octet-stream")):
                    return (c, "OK")
        except Exception:
            pass
        return (c, "DEAD")

async def main():
    os.makedirs("public", exist_ok=True)
    timeout = aiohttp.ClientTimeout(total=8, sock_connect=5, sock_read=5)
    canales, vistas = [], set()

    async with aiohttp.ClientSession(timeout=timeout, connector=aiohttp.TCPConnector(limit=35, ssl=False)) as s:
        for src in URLS_FUENTE:
            async with s.get(src) as r:
                for c in parsear_m3u(await r.text()):
                    if c["url"] not in vistas:
                        vistas.add(c["url"])
                        canales.append(c)

        sem = asyncio.Semaphore(35)
        res = await asyncio.gather(*(probar(s, sem, c) for c in canales))

    activos = [c for c, st in res if st == "OK"]
    con_geo = [c for c, st in res if st in ("OK", "GEO")]

    url_epg = f"{BASE_URL_PAGES}/guide.xml.gz" if BASE_URL_PAGES else "guide.xml.gz"
    for nombre_arch, lista in (("public/lista_activa.m3u8", activos), ("public/lista_completa_con_geo.m3u8", con_geo)):
        with open(nombre_arch, "w", encoding="utf-8") as f:
            f.write(f'#EXTM3U url-tvg="{url_epg}"\n')
            for c in lista:
                f.write("\n".join(c["bloque"]) + "\n" + c["url"] + "\n")

    # Generar channels.xml filtrado para iptv-org/epg
    ids = {c["tvg_id"] for c in con_geo if c["tvg_id"]} | {c["tvg_id"].split("@")[0] for c in con_geo if c["tvg_id"]}
    raiz, vistos = ET.Element("channels"), set()
    for sitio in SITIOS_EPG:
        for ruta in glob.glob(f"epg_repo/sites/{sitio}/*.channels.xml"):
            try:
                for ch in ET.parse(ruta).getroot().findall("channel"):
                    xid = ch.attrib.get("xmltv_id", "")
                    if xid and (xid in ids or xid.split("@")[0] in ids) and xid not in vistos:
                        vistos.add(xid)
                        raiz.append(ch)
            except Exception:
                pass
    ET.ElementTree(raiz).write("channels.xml", encoding="utf-8", xml_declaration=True)
    print(f"Listos: {len(activos)} activos, {len(con_geo)} con geo, {len(vistos)} canales con EPG.")

if __name__ == "__main__":
    asyncio.run(main())
