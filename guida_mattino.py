"""Guida del mattino di Max: legge il Calendario Notion di Instagram e manda su Telegram cosa fare oggi e perché.

Due messaggi al giorno, avviati da cron-job.org (come il giro di pubblicazione):
  tipo=guida  (ore 8:15)  l'elenco di cosa fare oggi, con il motivo
  tipo=sprone (ore 8:30)  quello che resta ancora da fare, partendo dalla prima cosa
Solo LETTURA su Notion: questo programma non cambia mai nulla nel calendario e non pubblica nulla.
Con DRY_RUN=1 stampa il messaggio invece di mandarlo.

Prima versione (04/12/2026): solo il calendario di Instagram. Gli altri calendari (Facebook, YouTube, LinkedIn)
si aggiungono dopo, e la guida sul resto del lavoro (To-do) è una decisione ancora aperta.
Regola di Max: un reel di prova alla volta viene diffuso ai follower, dopo aver guardato i numeri a 24 ore.
Le chiavi (NOTION_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID) arrivano dalle variabili d'ambiente (GitHub Secrets)."""
import datetime as dt, json, os, sys, urllib.error, urllib.parse, urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")  # le emoji non si stampano nella console di Windows senza questo
except Exception:
    pass

CALENDARIO = "42b00e43-cd74-8185-b627-000b191a7add"
LINK_CALENDARIO = "https://app.notion.com/p/42b00e43cd7481a6872bc23a5c31634a"
FINESTRA_ORE = 3          # come nello script di pubblicazione: oltre questo ritardo il contenuto non esce più da solo
ORE_PROVA = 24            # dopo quante ore si guardano i numeri di un reel di prova
GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]


def carica_chiavi_locali():
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        return
    f = os.path.expanduser(r"~\.fte-automazione\chiavi.env")
    if os.path.exists(f):
        for riga in open(f, encoding="utf-8"):
            riga = riga.strip()
            if riga and not riga.startswith("#") and "=" in riga:
                k, v = riga.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


carica_chiavi_locali()
E = os.environ
for _k in ("NOTION_TOKEN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
    if _k in E:
        E[_k] = "".join(E[_k].split()).strip("\"'")
print("Lunghezze chiavi (non i valori): Notion", len(E.get("NOTION_TOKEN", "")), "| Telegram bot",
      len(E.get("TELEGRAM_BOT_TOKEN", "")), "| chat", len(E.get("TELEGRAM_CHAT_ID", "")))
DRY = E.get("DRY_RUN") == "1"
TIPO = (E.get("TIPO") or (sys.argv[1] if len(sys.argv) > 1 else "guida")).strip().lower()


def fuso():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Rome")
    except Exception:
        return dt.timezone(dt.timedelta(hours=1))  # solo per le prove locali senza database dei fusi


ROMA = fuso()


def http(method, url, headers=None, data=None, timeout=60):
    req = urllib.request.Request(url, method=method, headers=headers or {}, data=data)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {url.split('?')[0].split('/bot')[0]} -> {e.code}: {e.read().decode()[:300]}")


def notion(method, path, body=None):
    r = http(method, "https://api.notion.com/v1/" + path,
             {"Authorization": "Bearer " + E["NOTION_TOKEN"], "Notion-Version": "2025-09-03", "Content-Type": "application/json"},
             json.dumps(body).encode() if body is not None else None)
    return json.load(r)


def testo(p, nome):
    return "".join(x["plain_text"] for x in p.get(nome, {}).get("title") or p.get(nome, {}).get("rich_text") or [])


def casella(p, nome):
    return bool(p.get(nome, {}).get("checkbox"))


def sel(p, nome):
    return (p.get(nome, {}).get("select") or {}).get("name", "")


def data_ora(p, nome):
    d = p.get(nome, {}).get("date")
    if not d or not d.get("start"):
        return None, False
    s = d["start"]
    conora = "T" in s
    x = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if not conora:
        x = dt.datetime.combine(x.date(), dt.time(0, 0), tzinfo=ROMA)
    elif x.tzinfo is None:
        x = x.replace(tzinfo=ROMA)
    return x, conora


def leggi_righe(da):
    filtro = {"property": "Data pubblicazione", "date": {"on_or_after": da.date().isoformat()}}
    righe, cur = [], None
    while True:
        corpo = {"filter": filtro, "page_size": 100}
        if cur:
            corpo["start_cursor"] = cur
        r = notion("POST", f"data_sources/{CALENDARIO}/query", corpo)
        righe += r["results"]
        if not r.get("has_more"):
            return righe
        cur = r["next_cursor"]


def cosa_manca(p, formato):
    m = []
    if not casella(p, "Contenuto approvato"):
        m.append("contenuto")
    if not casella(p, "File approvati"):
        m.append("file")
    if formato != "Storia" and not casella(p, "Didascalia approvata"):
        m.append("didascalia")
    if (p.get("Copertina", {}).get("files") or []) and not casella(p, "Copertina approvata"):
        m.append("copertina")
    if not casella(p, "Pubblica su Instagram"):
        m.append("casella \"Pubblica su Instagram\"")
    return m


def ore_fa(adesso, quando):
    return int((adesso - quando).total_seconds() // 3600)


def costruisci():
    adesso = dt.datetime.now(dt.timezone.utc)
    oggi = adesso.astimezone(ROMA).date()
    righe = leggi_righe(adesso - dt.timedelta(days=45))
    azioni, attese, programmati = [], [], 0
    provati_da_guardare = []
    for r in righe:
        p = r["properties"]
        titolo = testo(p, "Titolo contenuto").strip() or "(senza titolo)"
        formato = sel(p, "Formato")
        stato = sel(p, "Stato")
        quando, conora = data_ora(p, "Data pubblicazione")
        if not quando:
            continue
        locale = quando.astimezone(ROMA)
        pubblicato = casella(p, "Pubblicato su Instagram")
        prova = casella(p, "Reel di prova")
        if pubblicato:
            if prova and stato != "📣 Diffuso":
                h = ore_fa(adesso, quando)
                if h >= ORE_PROVA:
                    provati_da_guardare.append((quando, titolo, h))
                else:
                    attese.append(f"⏳ «{titolo}» è in prova da {h} ore: i numeri si guardano tra circa {ORE_PROVA - h} ore.")
            continue
        manca = cosa_manca(p, formato)
        giorno = locale.date()
        if giorno < oggi or (giorno == oggi and conora and quando <= adesso - dt.timedelta(hours=FINESTRA_ORE)):
            if not manca:
                azioni.append((0, f"⚠️ «{titolo}» doveva uscire il {locale.day} {MESI[locale.month - 1]} alle {locale:%H:%M} e non è uscito. "
                                  f"Perché: le approvazioni ci sono, quindi lo script ha avuto un problema. Cosa fare: guarda su GitHub la scheda Actions del repository fte-instagram e scrivimi cosa vedi."))
            else:
                azioni.append((0, f"⚠️ «{titolo}» aveva una data passata ({locale.day} {MESI[locale.month - 1]}) e non è uscito. "
                                  f"Perché: mancava {', '.join(manca)}. Cosa fare: o lo sistemi e cambi la data, o lo togli dal calendario."))
            continue
        if giorno == oggi:
            programmati += 1
            ora = f" alle {locale:%H:%M}" if conora else " (senza orario: non uscirà da solo)"
            if manca or not conora:
                if not conora:
                    manca = manca + ["orario"]
                azioni.append((1, f"🔴 Oggi doveva uscire «{titolo}»{ora}, ma manca: {', '.join(manca)}. "
                                  f"Perché: senza queste spunte lo script non lo pubblica. Cosa fare: completa le spunte nella riga."))
            else:
                attese.append(f"✅ Oggi esce da solo «{titolo}»{ora}. Non devi fare niente.")
        elif giorno <= oggi + dt.timedelta(days=7):
            programmati += 1
            if giorno <= oggi + dt.timedelta(days=3) and manca:
                azioni.append((3, f"🟡 «{titolo}» esce il {locale.day} {MESI[locale.month - 1]} e ancora manca: {', '.join(manca)}. "
                                  f"Perché: se resta così il giorno dopo non esce. Cosa fare: rivedi la riga e spunta quando va bene."))
    provati_da_guardare.sort()
    for i, (_, titolo, h) in enumerate(provati_da_guardare):
        if i == 0:
            azioni.append((2, f"👀 Il reel di prova «{titolo}» è uscito da {h} ore. Perché: è il momento di guardare i numeri. "
                              f"Cosa fare: apri il reel nell'app, guarda le visualizzazioni e, se va bene, tocca «Condividi con tutti». "
                              f"Poi nel calendario metti Stato = Diffuso e la Data diffusione."))
        else:
            attese.append(f"📌 Anche «{titolo}» è pronto per guardare i numeri ({h} ore), ma ne diffondi uno al giorno: aspetta domani.")
    if programmati == 0:
        azioni.append((4, "📅 Nessun contenuto programmato nei prossimi 7 giorni. Perché: il calendario si svuota e non esce niente. "
                          "Cosa fare: dimmi di preparare i prossimi contenuti."))
    azioni.sort(key=lambda x: x[0])
    return [a for _, a in azioni], attese, oggi


def messaggio(azioni, attese, oggi):
    intest = f"{GIORNI[oggi.weekday()].capitalize()} {oggi.day} {MESI[oggi.month - 1]}"
    if TIPO == "sprone":
        if not azioni:
            return f"Ore 8:30, {intest}. Sul calendario Instagram è tutto a posto. Vai tranquillo."
        n = len(azioni)
        cosa = "1 cosa" if n == 1 else f"{n} cose"
        prima = azioni[0]
        return (f"Ore 8:30, {intest}. Ti resta ancora {cosa} sul calendario Instagram.\n\n"
                f"Comincia da questa, è la più urgente:\n{prima}\n\n"
                f"Falla adesso, poi non ci pensi più.\n{LINK_CALENDARIO}")
    righe = [f"Guida del mattino, {intest}."]
    if azioni:
        righe += ["", "Da fare oggi:"] + [f"{i}. {a}" for i, a in enumerate(azioni, 1)]
    else:
        righe += ["", "Niente da fare oggi sul calendario Instagram. ✅"]
    if attese:
        righe += ["", "Già a posto o in attesa:"] + attese
    righe += ["", LINK_CALENDARIO]
    return "\n".join(righe)


def manda_telegram(t):
    dati = urllib.parse.urlencode({"chat_id": E["TELEGRAM_CHAT_ID"], "text": t, "disable_web_page_preview": "true"}).encode()
    r = json.load(http("POST", f"https://api.telegram.org/bot{E['TELEGRAM_BOT_TOKEN']}/sendMessage",
                       {"Content-Type": "application/x-www-form-urlencoded"}, dati))
    if not r.get("ok"):
        raise RuntimeError("Telegram non ha accettato il messaggio")


def main():
    azioni, attese, oggi = costruisci()
    t = messaggio(azioni, attese, oggi)
    if DRY:
        print(f"--- PROVA ({TIPO}), non mando niente ---\n{t}")
        return
    manda_telegram(t)
    print(f"Messaggio '{TIPO}' mandato su Telegram: {len(azioni)} da fare, {len(attese)} in attesa.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("ERRORE:", e)
        sys.exit(1)
