#!/usr/bin/env python3
"""
Bot d'alertes de prix (crypto, actions/ETF, forex) -> Telegram.
Tourne toutes les ~15 min via GitHub Actions. Aucune dépendance à installer.

Cours : Yahoo Finance (et CoinGecko en secours pour les cryptos).
Fichiers :
  watchlist.json  ta liste, tes alertes et tes réglages (modifiable à la main ou via Telegram)
  etat.json       mémoire interne du bot (ne pas modifier)
"""
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER_LISTE = os.path.join(DOSSIER, "watchlist.json")
FICHIER_ETAT = os.path.join(DOSSIER, "etat.json")

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
REARMEMENT = 0.01      # une alerte de seuil se réarme quand le prix revient 1 % de l'autre côté
ECHECS_AVANT_AVERTISSEMENT = 4   # ~1 h sans cours avant de te prévenir

LISTE_PAR_DEFAUT = {
    "recap_heure": 8,
    "variation": {"crypto": 5, "actions": 3, "forex": 1},
    "suivis": ["BTC-USD", "ETH-USD", "^FCHI", "^GSPC", "EURUSD=X"],
    "alertes": [],
}

ALIAS = {
    "BTC": "BTC-USD", "BITCOIN": "BTC-USD", "ETH": "ETH-USD", "ETHEREUM": "ETH-USD",
    "SOL": "SOL-USD", "SOLANA": "SOL-USD", "BNB": "BNB-USD", "XRP": "XRP-USD",
    "ADA": "ADA-USD", "DOGE": "DOGE-USD",
    "CAC": "^FCHI", "CAC40": "^FCHI", "SP500": "^GSPC", "S&P500": "^GSPC", "SPX": "^GSPC",
    "NASDAQ": "^IXIC", "DOW": "^DJI", "DOWJONES": "^DJI", "DAX": "^GDAXI",
    "OR": "GC=F", "GOLD": "GC=F", "PETROLE": "BZ=F", "PÉTROLE": "BZ=F", "BRENT": "BZ=F",
}
NOMS = {
    "BTC-USD": "Bitcoin", "ETH-USD": "Ethereum", "SOL-USD": "Solana", "BNB-USD": "BNB",
    "XRP-USD": "XRP", "ADA-USD": "Cardano", "DOGE-USD": "Dogecoin",
    "BTC-EUR": "Bitcoin (€)", "ETH-EUR": "Ethereum (€)",
    "^FCHI": "CAC 40", "^GSPC": "S&P 500", "^IXIC": "Nasdaq", "^DJI": "Dow Jones",
    "^GDAXI": "DAX", "GC=F": "Or", "BZ=F": "Pétrole Brent",
}
DEVISES = {"EUR", "USD", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "DZD", "MAD",
           "TND", "CNY", "TRY", "XOF", "SEK", "NOK", "AED", "SAR"}
COINGECKO = {"BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "BNB": "binancecoin",
             "XRP": "ripple", "ADA": "cardano", "DOGE": "dogecoin"}
SYMBOLES_DEVISE = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CHF": "CHF"}
TITRES = {"crypto": "₿ Crypto", "actions": "📈 Actions / indices", "forex": "💱 Forex"}

AIDE = (
    "🤖 <b>Commandes</b>\n"
    "/prix BTC : cours actuel (sans rien : toute ta liste)\n"
    "/ajoute BTC &gt; 100000 : alerte si ça passe au-dessus\n"
    "/ajoute ETH &lt; 3000 : alerte si ça passe en dessous\n"
    "/liste : ta liste et tes alertes\n"
    "/supprime 2 : supprime l'alerte n°2\n"
    "/suivre AAPL : ajoute un actif à ta liste\n"
    "/retirer AAPL : retire un actif (et ses alertes)\n"
    "/variation crypto 5 : seuil d'alerte de variation du jour, en %\n"
    "/heure 8 : heure du récap quotidien (/heure off pour l'arrêter)\n"
    "/recap : récap tout de suite\n\n"
    "<b>Symboles</b> : BTC, ETH, SOL, CAC40, SP500, NASDAQ, OR, EURUSD… "
    "ou n'importe quel symbole Yahoo Finance (AAPL, MC.PA pour LVMH, CW8.PA…).\n\n"
    "⏱ Je lis tes messages toutes les 15 min environ : la réponse peut mettre quelques minutes."
)
COMMANDES_MENU = [
    ("prix", "Cours actuel"), ("ajoute", "Nouvelle alerte de prix"),
    ("liste", "Ta liste et tes alertes"), ("supprime", "Supprimer une alerte"),
    ("suivre", "Ajouter un actif"), ("retirer", "Retirer un actif"),
    ("variation", "Seuils de variation du jour"), ("heure", "Heure du récap"),
    ("recap", "Récap maintenant"), ("aide", "Toutes les commandes"),
]


# ---------------------------------------------------------------- fichiers
def charger(chemin, defaut):
    try:
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return json.loads(json.dumps(defaut))


def sauver(chemin, donnees):
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(donnees, f, ensure_ascii=False, indent=2)
        f.write("\n")


# ---------------------------------------------------------------- réseau
def http_json(url, data=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA,
                                                          "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def telegram(methode, **params):
    if not TOKEN:
        return None
    data = urllib.parse.urlencode(params).encode()
    try:
        return http_json(f"https://api.telegram.org/bot{TOKEN}/{methode}", data)
    except Exception as e:  # noqa: BLE001
        print(f"[telegram] {methode} a échoué : {e}", file=sys.stderr)
        return None


def envoyer(texte, chat_id=None):
    chat_id = chat_id or CHAT_ID
    while texte:
        morceau, texte = texte[:4000], texte[4000:]
        telegram("sendMessage", chat_id=chat_id, text=morceau, parse_mode="HTML",
                 disable_web_page_preview="true")


# ---------------------------------------------------------------- symboles & cours
def normaliser(saisie):
    s = saisie.strip().upper().replace(" ", "")
    if s in ALIAS:
        return ALIAS[s]
    sans_barre = s.replace("/", "")
    if len(sans_barre) == 6 and sans_barre[:3] in DEVISES and sans_barre[3:] in DEVISES:
        return sans_barre + "=X"
    return s


def categorie(sym):
    if sym.endswith("=X"):
        return "forex"
    if re.fullmatch(r"[A-Z0-9]{2,10}-(USD|EUR|USDT)", sym):
        return "crypto"
    return "actions"


def nom(sym, cours=None):
    if sym in NOMS:
        return NOMS[sym]
    if sym.endswith("=X") and len(sym) == 8:
        return f"{sym[:3]}/{sym[3:6]}"
    if cours and cours.get("nom"):
        return cours["nom"]
    return sym


def cours_yahoo(sym):
    q = urllib.parse.quote(sym, safe="")
    for hote in ("query1", "query2"):
        url = f"https://{hote}.finance.yahoo.com/v8/finance/chart/{q}?range=1d&interval=5m"
        try:
            d = http_json(url)
            res = (d.get("chart") or {}).get("result") or []
            if not res:
                return None  # symbole inconnu
            meta = res[0].get("meta", {})
            prix = meta.get("regularMarketPrice")
            if prix is None:
                closes = (((res[0].get("indicators") or {}).get("quote") or [{}])[0]
                          .get("close") or [])
                closes = [c for c in closes if c is not None]
                prix = closes[-1] if closes else None
            if prix is None:
                return None
            return {
                "prix": float(prix),
                "veille": meta.get("chartPreviousClose") or meta.get("previousClose"),
                "devise": meta.get("currency") or "",
                "heure": meta.get("regularMarketTime"),
                "fuseau": meta.get("exchangeTimezoneName") or "UTC",
                "nom": meta.get("shortName") or meta.get("longName"),
            }
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            print(f"[yahoo] {sym} via {hote} : HTTP {e.code}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"[yahoo] {sym} via {hote} : {e}", file=sys.stderr)
    return None


def cours_coingecko(sym):
    base, _, devise = sym.partition("-")
    ident = COINGECKO.get(base)
    if not ident or devise not in ("USD", "EUR"):
        return None
    url = ("https://api.coingecko.com/api/v3/simple/price?ids=" + ident +
           f"&vs_currencies={devise.lower()}&include_24hr_change=true"
           "&include_last_updated_at=true")
    try:
        d = http_json(url)[ident]
        prix = float(d[devise.lower()])
        var = d.get(f"{devise.lower()}_24h_change")
        return {
            "prix": prix,
            "veille": prix / (1 + var / 100) if var is not None else None,
            "devise": devise,
            "heure": d.get("last_updated_at"),
            "fuseau": "UTC",
            "nom": None,
        }
    except Exception as e:  # noqa: BLE001
        print(f"[coingecko] {sym} : {e}", file=sys.stderr)
        return None


_cache = {}


def cours(sym):
    if sym not in _cache:
        c = cours_yahoo(sym)
        if c is None and categorie(sym) == "crypto":
            c = cours_coingecko(sym)
        _cache[sym] = c
    return _cache[sym]


def variation_jour(c):
    if not c or not c.get("veille"):
        return None
    return (c["prix"] - c["veille"]) / c["veille"] * 100


# ---------------------------------------------------------------- formatage
def fnombre(x, decimales=None):
    if decimales is None:
        decimales = 2 if abs(x) >= 10 else 4
    s = f"{x:,.{decimales}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", " ")


def fprix(sym, valeur, devise=""):
    n = fnombre(valeur)
    if sym.startswith("^"):
        return n + " pts"
    if categorie(sym) == "forex":
        return n
    return f"{n} {SYMBOLES_DEVISE.get(devise, devise)}".strip()


def fpct(p):
    signe = "+" if p >= 0 else "−"
    return f"{signe}{abs(p):.2f} %".replace(".", ",")


def ferme(c, maintenant):
    """Vrai si le dernier cours date de plus de 3 h (marché fermé, week-end…)."""
    if not c or not c.get("heure"):
        return False
    return maintenant.timestamp() - c["heure"] > 3 * 3600


def ligne_cours(sym, c, maintenant):
    e = html.escape
    if not c:
        return f"⚪ {e(nom(sym))} : cours indisponible"
    var = variation_jour(c)
    pastille = "⚪" if var is None else ("🟢" if var >= 0 else "🔴")
    txt = f"{pastille} {e(nom(sym, c))} : <b>{fprix(sym, c['prix'], c['devise'])}</b>"
    if var is not None:
        txt += f" ({fpct(var)})"
    if categorie(sym) != "crypto" and ferme(c, maintenant):
        txt += " · fermé"
    return txt


def texte_recap(liste, maintenant, titre):
    groupes = {"crypto": [], "actions": [], "forex": []}
    for sym in liste["suivis"]:
        groupes[categorie(sym)].append(ligne_cours(sym, cours(sym), maintenant))
    lignes = [titre]
    for cat, items in groupes.items():
        if items:
            lignes += ["", f"<b>{TITRES[cat]}</b>"] + items
    actives = [a for a in liste["alertes"]]
    if actives:
        lignes += ["", f"🔔 {len(actives)} alerte(s) de prix en place : /liste"]
    return "\n".join(lignes)


def texte_liste(liste):
    e = html.escape
    lignes = ["📋 <b>Ta liste</b>"]
    lignes += [f"• {e(nom(s))} <code>{e(s)}</code>" for s in liste["suivis"]] or ["(vide)"]
    lignes += ["", "🔔 <b>Alertes de prix</b>"]
    if liste["alertes"]:
        for a in liste["alertes"]:
            mot = "au-dessus de" if a["sens"] == ">" else "en dessous de"
            etat = " (déjà franchie)" if a.get("declenchee") else ""
            lignes.append(f"#{a['id']} {e(nom(a['symbole']))} {mot} "
                          f"{fprix(a['symbole'], a['prix'], a.get('devise', ''))}{etat}")
    else:
        lignes.append("Aucune. Exemple : /ajoute BTC &gt; 100000")
    v = liste["variation"]
    lignes += ["", "📊 <b>Variation du jour</b> : alerte à partir de "
               f"{v.get('crypto', 0)} % (crypto), {v.get('actions', 0)} % (actions), "
               f"{v.get('forex', 0)} % (forex)"]
    h = liste.get("recap_heure")
    lignes.append("☀️ <b>Récap</b> : " + (f"chaque jour vers {h} h" if h is not None
                                          else "désactivé"))
    return "\n".join(lignes)


# ---------------------------------------------------------------- commandes
def propre(x):
    """7.0 -> 7, 2.5 -> 2.5"""
    return int(x) if float(x).is_integer() else x


def lire_prix(texte):
    s = re.sub(r"[\s  $€]", "", texte)
    if not s:
        return None
    if "," in s and "." in s:
        dernier = max(s.rfind(","), s.rfind("."))
        s = re.sub(r"[.,]", "", s[:dernier]) + "." + s[dernier + 1:]
    elif s.count(",") == 1:
        s = s.replace(",", ".")
    elif s.count(",") > 1 or s.count(".") > 1:
        s = s.replace(",", "").replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def traiter_commande(texte, liste, etat):
    """Retourne la réponse à envoyer (ou None)."""
    e = html.escape
    texte = texte.strip()
    if not texte.startswith("/"):
        return "Tape /aide pour voir ce que je sais faire."
    tete, _, reste = texte.partition(" ")
    cmd = tete[1:].split("@")[0].lower()
    reste = reste.strip()
    maintenant = datetime.now(PARIS)

    if cmd in ("start", "aide", "help"):
        return AIDE

    if cmd == "liste":
        return texte_liste(liste)

    if cmd == "prix":
        if not reste:
            return texte_recap(liste, maintenant, "💹 <b>Cours actuels</b>")
        return "\n".join(ligne_cours(normaliser(s), cours(normaliser(s)), maintenant)
                         for s in reste.split())

    if cmd == "recap":
        etat["recap_maintenant"] = True
        return None

    if cmd == "ajoute":
        m = re.match(r"^([^<>\s]+)\s*([<>])?\s*(.+)$", reste)
        prix = lire_prix(m.group(3)) if m else None
        if not m or prix is None or prix <= 0:
            return "Format : /ajoute BTC &gt; 100000  ou  /ajoute ETH &lt; 3000"
        sym = normaliser(m.group(1))
        c = cours(sym)
        if not c:
            return f"❓ Je ne trouve pas de cours pour « {e(m.group(1))} »."
        sens = m.group(2) or (">" if prix > c["prix"] else "<")
        nouvel_id = max([a["id"] for a in liste["alertes"]] + [0]) + 1
        deja = c["prix"] > prix if sens == ">" else c["prix"] < prix
        liste["alertes"].append({"id": nouvel_id, "symbole": sym, "sens": sens,
                                 "prix": prix, "devise": c["devise"], "declenchee": deja})
        if sym not in liste["suivis"]:
            liste["suivis"].append(sym)
        mot = "au-dessus de" if sens == ">" else "en dessous de"
        rep = (f"✅ Alerte #{nouvel_id} : {e(nom(sym, c))} {mot} "
               f"{fprix(sym, prix, c['devise'])}\n"
               f"Actuellement : {fprix(sym, c['prix'], c['devise'])}")
        if deja:
            rep += ("\n⚠️ C'est déjà le cas en ce moment : je te préviendrai "
                    "la prochaine fois que ça repasse ce seuil.")
        return rep

    if cmd == "supprime":
        if not reste:
            return "Format : /supprime 2  (le numéro est dans /liste)"
        if reste.lstrip("#").isdigit():
            n = int(reste.lstrip("#"))
            avant = len(liste["alertes"])
            liste["alertes"] = [a for a in liste["alertes"] if a["id"] != n]
            return (f"🗑 Alerte #{n} supprimée." if len(liste["alertes"]) < avant
                    else f"Pas d'alerte #{n}. Regarde /liste.")
        sym = normaliser(reste)
        avant = len(liste["alertes"])
        liste["alertes"] = [a for a in liste["alertes"] if a["symbole"] != sym]
        return f"🗑 {avant - len(liste['alertes'])} alerte(s) supprimée(s) pour {e(nom(sym))}."

    if cmd == "suivre":
        if not reste:
            return "Format : /suivre AAPL"
        sym = normaliser(reste)
        if sym in liste["suivis"]:
            return f"{e(nom(sym))} est déjà dans ta liste."
        c = cours(sym)
        if not c:
            return f"❓ Je ne trouve pas de cours pour « {e(reste)} »."
        liste["suivis"].append(sym)
        return f"👀 {e(nom(sym, c))} ajouté : {ligne_cours(sym, c, maintenant)}"

    if cmd == "retirer":
        if not reste:
            return "Format : /retirer AAPL"
        sym = normaliser(reste)
        if sym not in liste["suivis"]:
            return f"{e(nom(sym))} n'est pas dans ta liste."
        liste["suivis"].remove(sym)
        liste["alertes"] = [a for a in liste["alertes"] if a["symbole"] != sym]
        return f"👋 {e(nom(sym))} retiré de ta liste (et ses alertes)."

    if cmd == "variation":
        mots = reste.lower().split()
        if not mots:
            v = liste["variation"]
            return (f"Seuils actuels : crypto {v['crypto']} %, actions {v['actions']} %, "
                    f"forex {v['forex']} %.\nExemple : /variation crypto 7  ·  /variation off")
        if mots[0] == "off":
            liste["variation"] = {"crypto": 0, "actions": 0, "forex": 0}
            return "🔕 Alertes de variation désactivées."
        cats = {"crypto": "crypto", "actions": "actions", "action": "actions",
                "forex": "forex", "devises": "forex"}
        if len(mots) == 2 and mots[0] in cats and lire_prix(mots[1]) is not None:
            liste["variation"][cats[mots[0]]] = propre(lire_prix(mots[1]))
            return f"✅ Variation {cats[mots[0]]} : alerte à partir de {mots[1]} %."
        if len(mots) == 1 and lire_prix(mots[0]) is not None:
            for k in liste["variation"]:
                liste["variation"][k] = propre(lire_prix(mots[0]))
            return f"✅ Variation : alerte à partir de {mots[0]} % pour tout."
        return "Format : /variation crypto 5  (ou actions / forex, ou off)"

    if cmd == "heure":
        if reste.lower() == "off":
            liste["recap_heure"] = None
            return "🔕 Récap quotidien désactivé."
        if reste.isdigit() and 0 <= int(reste) <= 23:
            liste["recap_heure"] = int(reste)
            etat["recap_date"] = maintenant.date().isoformat()  # pas de récap surprise aujourd'hui
            return f"✅ Récap chaque jour vers {int(reste)} h (heure de Paris)."
        return "Format : /heure 8  (ou /heure off)"

    return "Commande inconnue. Tape /aide."


def lire_messages(liste, etat):
    res = telegram("getUpdates", offset=etat.get("offset", 0), timeout=0,
                   allowed_updates='["message"]')
    if not res or not res.get("ok"):
        return
    for maj in res.get("result", []):
        etat["offset"] = maj["update_id"] + 1
        msg = maj.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != CHAT_ID:
            continue  # bot privé : on ignore les autres
        reponse = traiter_commande(msg.get("text") or "", liste, etat)
        if reponse:
            envoyer(reponse)


# ---------------------------------------------------------------- surveillance
def surveiller(liste, etat, maintenant):
    symboles = list(dict.fromkeys(liste["suivis"] + [a["symbole"] for a in liste["alertes"]]))
    echecs = etat.setdefault("echecs", {})
    deja_envoye = etat.setdefault("variations", {})

    for sym in symboles:
        c = cours(sym)
        if not c:
            if echecs.get(sym, 0) >= ECHECS_AVANT_AVERTISSEMENT:
                continue  # déjà prévenu : on ne change plus rien jusqu'au retour du cours
            echecs[sym] = echecs.get(sym, 0) + 1
            if echecs[sym] == ECHECS_AVANT_AVERTISSEMENT:
                envoyer(f"⚠️ Je n'arrive plus à récupérer le cours de {html.escape(nom(sym))} "
                        "depuis environ 1 h. Je réessaie tout seul.")
            continue
        echecs.pop(sym, None)
        prix = c["prix"]

        # 1) alertes de seuil
        for a in liste["alertes"]:
            if a["symbole"] != sym:
                continue
            franchi = prix > a["prix"] if a["sens"] == ">" else prix < a["prix"]
            revenu = (prix < a["prix"] * (1 - REARMEMENT) if a["sens"] == ">"
                      else prix > a["prix"] * (1 + REARMEMENT))
            if franchi and not a.get("declenchee"):
                a["declenchee"] = True
                fleche = "🚀" if a["sens"] == ">" else "📉"
                mot = "est passé au-dessus de" if a["sens"] == ">" else "est passé sous"
                envoyer(f"{fleche} <b>{html.escape(nom(sym, c))}</b> {mot} "
                        f"{fprix(sym, a['prix'], c['devise'])}\n"
                        f"Cours : <b>{fprix(sym, prix, c['devise'])}</b>\n"
                        f"<i>Alerte #{a['id']} · /supprime {a['id']} pour l'enlever</i>")
            elif revenu and a.get("declenchee"):
                a["declenchee"] = False  # réarmée en silence

        # 2) forte variation du jour (paliers : 5 %, 10 %, 15 %…)
        seuil = liste["variation"].get(categorie(sym), 0) or 0
        var = variation_jour(c)
        if seuil > 0 and var is not None and abs(var) >= seuil:
            palier = int(abs(var) // seuil)
            fuseau = ZoneInfo(c.get("fuseau") or "UTC")
            seance = (datetime.fromtimestamp(c["heure"], fuseau).date().isoformat()
                      if c.get("heure") else maintenant.date().isoformat())
            sens = "+" if var > 0 else "-"
            cle = f"{sym}|{seance}|{sens}{palier}"
            if cle not in deja_envoye:
                deja_envoye[cle] = 1
                emoji = "🟢⬆️" if var > 0 else "🔴⬇️"
                envoyer(f"{emoji} <b>{html.escape(nom(sym, c))}</b> {fpct(var)} aujourd'hui\n"
                        f"Cours : <b>{fprix(sym, prix, c['devise'])}</b>")

    # ménage : on oublie les variations de plus de 7 jours
    limite = (maintenant - timedelta(days=7)).date().isoformat()
    for cle in list(deja_envoye):
        if cle.split("|")[1] < limite:
            del deja_envoye[cle]


def recap_si_besoin(liste, etat, maintenant):
    aujourd_hui = maintenant.date().isoformat()
    h = liste.get("recap_heure")
    a_faire = etat.pop("recap_maintenant", False)
    if h is not None and maintenant.hour >= h and etat.get("recap_date") != aujourd_hui:
        etat["recap_date"] = aujourd_hui
        a_faire = True
    if a_faire:
        titre = f"☀️ <b>Récap du {maintenant:%d/%m} · {maintenant:%H:%M}</b>"
        envoyer(texte_recap(liste, maintenant, titre))


# ---------------------------------------------------------------- démarrage
def mode_trouver_chat_id(etat):
    """Pas encore de TELEGRAM_CHAT_ID : on répond à chaque message avec son chat ID."""
    res = telegram("getUpdates", offset=etat.get("offset", 0), timeout=0)
    trouves = 0
    for maj in (res or {}).get("result", []):
        etat["offset"] = maj["update_id"] + 1
        chat = (maj.get("message") or {}).get("chat") or {}
        if chat.get("id") is None:
            continue
        trouves += 1
        print(f"Chat ID trouvé : {chat['id']}")
        envoyer(f"👋 Ton chat ID : <code>{chat['id']}</code>\n\n"
                "Copie ce numéro dans GitHub : Settings → Secrets and variables → Actions "
                "→ New repository secret, nom <b>TELEGRAM_CHAT_ID</b>.", chat_id=chat["id"])
    if not trouves:
        print("Aucun message reçu. Envoie « salut » à ton bot sur Telegram, "
              "puis relance le workflow.")


def main():
    if not TOKEN:
        print("Il manque le secret TELEGRAM_TOKEN (voir le guide).", file=sys.stderr)
        sys.exit(1)

    liste = charger(FICHIER_LISTE, LISTE_PAR_DEFAUT)
    for cle, val in LISTE_PAR_DEFAUT.items():
        liste.setdefault(cle, json.loads(json.dumps(val)))
    etat = charger(FICHIER_ETAT, {"offset": 0})

    if not CHAT_ID:
        mode_trouver_chat_id(etat)
    else:
        maintenant = datetime.now(PARIS)
        if not etat.get("bienvenue"):
            telegram("setMyCommands", commands=json.dumps(
                [{"command": c, "description": d} for c, d in COMMANDES_MENU]))
            envoyer("✅ <b>Bot connecté !</b> Je surveille ta liste toutes les 15 min environ.\n\n"
                    + AIDE)
            etat["bienvenue"] = True
            etat["recap_maintenant"] = True  # premier récap pour voir à quoi ça ressemble
        lire_messages(liste, etat)
        surveiller(liste, etat, maintenant)
        recap_si_besoin(liste, etat, maintenant)

    sauver(FICHIER_LISTE, liste)
    sauver(FICHIER_ETAT, etat)


if __name__ == "__main__":
    main()
