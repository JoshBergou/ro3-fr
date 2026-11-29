#!/usr/bin/env python3
"""
ro3_translate.py - Traduction automatique EN -> FR (sans accents) pour RO3Emu.

Aucune dependance (bibliotheque standard uniquement). Python 3.8+.
Fonctionne avec toute API "compatible OpenAI" (option --base-url) :
  Mistral (defaut) : https://api.mistral.ai/v1
  Groq (gratuit)   : --base-url https://api.groq.com/openai/v1 --key-env GROQ_API_KEY --model llama-3.3-70b-versatile
  OpenRouter       : --base-url https://openrouter.ai/api/v1 --key-env OPENROUTER_API_KEY --model <modele>
  Ollama (local, sans compte ni internet) :
                   --base-url http://localhost:11434/v1 --model qwen2.5:7b --batch 15

Commandes :
  prepare    : liste les textes anglais pas encore traduits
  translate  : traduit par lots via l'API, verifie, sauvegarde (reprenable)
  check      : verifie un fichier TSV (balises, accents, format)
  merge      : ajoute les nouvelles paires a en_overrides_fr.tsv

Exemple complet :
  export MISTRAL_API_KEY="votre_cle"          (Windows : set MISTRAL_API_KEY=votre_cle)
  python ro3_translate.py prepare  --json Localization_en.json --repo ./ro3-fr --work ./work
  python ro3_translate.py translate --work ./work --limit 500
  python ro3_translate.py check    --file ./work/translated.tsv
  python ro3_translate.py merge    --target ./ro3-fr/en_overrides_fr.tsv --src ./work/translated.tsv

Relancer "translate" reprend la ou il s'est arrete. Les textes refuses par les
controles vont dans work/rejected.tsv (a traduire a la main).

Mode test sans cle ni reseau : RO3_MOCK=1 python ro3_translate.py translate --work ./work --limit 20
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter

DEFAULT_BASE = "https://api.mistral.ai/v1"
DEFAULT_MODEL = "mistral-small-latest"
CFG = {"base": DEFAULT_BASE, "json_mode": True}

# Balises / tokens qui doivent rester strictement identiques
TOKEN_RE = re.compile(
    r"\$\{\d+\}|@\{\d+\}|\^\{\d+\}|%[sd]|</?[a-zA-Z#][^>]*>|\\[nrt]|\n|\r"
)
# Textes chinois : geres par loc_en.tsv, pas par en_overrides
CJK_RE = re.compile(r"[\u3400-\u9fff]")

# Termes deja fixes dans le jeu (anglais -> francais). A COMPLETER.
FIXED = {
    "Job Advance": "Evolution de classe",
    "Novice Trial": "Eprouve du Novice",
    "Eden Group": "Groupe Eden",
    "Ant Hell": "Nid de Fourmis",
    "Nail of World Law": "Clou de la Loi du Monde",
    "Nail of Cosmic Law": "Clou de la Loi Cosmique",
    "White Dove": "Colombe Blanche",
    "Fly Wing": "Aile de Mouche",
    "Butterfly Wing": "Aile de Papillon",
    "Sticky Mucus": "Gluanteuse",
    "Fluff": "Duvet",
    "PlayerName": "NomDuJoueur",
    "Mount": "Monture",
}

# Noms propres : doivent rester tels quels s'ils apparaissent. A COMPLETER.
INVARIABLES = [
    "Poring", "Fabre", "Chonchon", "Peco Peco", "Zeny", "Hollgrehenn",
    "Magnum Break", "Bash", "Prontera", "Geffen", "Morroc", "Payon", "Izlude",
    "Yggdrasil", "Freyja", "Baphomet", "MVP", "STR", "AGI", "VIT", "INT",
    "DEX", "LUK", "HP", "SP", "EXP", "DPS",
]

UI_VOCAB = {
    "Lv. / Level": "Niv. / Niveau",
    "JOB (niveau)": "CLASSE",
    "First/Second/Third/Fourth Job": "Premiere/Deuxieme/Troisieme/Quatrieme classe",
    "Guild": "Guilde", "Party": "Groupe", "Skill": "Competence",
    "Skill Points": "Points de competence", "Skill Build": "Build de competences",
    "Cooldown": "Delai de recuperation", "Backpack": "Sac a dos",
    "Channel (Ch.)": "Canal (Can.)", "Tradeable": "Echangeable",
    "Untradeable": "Non echangeable", "Equip": "Equiper", "Use": "Utiliser",
    "Confirm": "Confirmer", "Cancel": "Annuler", "Reward": "Recompense",
    "Quest": "Quete", "NPC": "PNJ",
}


# ------------------------------------------------------------- utilitaires
def esc(s):
    return (s.replace("\\", "\\\\").replace("\t", "\\t")
             .replace("\n", "\\n").replace("\r", "\\r"))


def load_tsv(path):
    d = {}
    if not os.path.exists(path):
        return d
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#") or "\t" not in line:
                continue
            k, v = line.split("\t", 1)
            d[k] = v
    return d


def strip_accents(s):
    for a, b in (("\u0153", "oe"), ("\u0152", "OE"), ("\u00e6", "ae"),
                 ("\u2019", "'"), ("\u2018", "'"),
                 ("\u201c", '"'), ("\u201d", '"'),
                 ("\u00a0", " "), ("\u202f", " "), ("\u3010", "["),
                 ("\u3011", "]")):
        s = s.replace(a, b)
    n = unicodedata.normalize("NFD", s)
    return unicodedata.normalize(
        "NFC", "".join(c for c in n if not unicodedata.combining(c)))


def needs_translation(s):
    if not s or not s.strip():
        return False
    if CJK_RE.search(s):
        return False
    plain = TOKEN_RE.sub(" ", s)
    if not re.search(r"[A-Za-z]{2,}", plain):
        return False  # symboles, balises, nombres seuls
    if " " not in s.strip() and ("_" in s or "/" in s or ".prefab" in s):
        return False  # noms de fichiers / identifiants
    return True


def validate(en, fr):
    """Retourne None si OK, sinon un texte d'erreur."""
    if not isinstance(fr, str) or not fr.strip():
        return "vide"
    if Counter(TOKEN_RE.findall(en)) != Counter(TOKEN_RE.findall(fr)):
        return "balises/tokens differents"
    extra = {c for c in fr if ord(c) > 127} - {c for c in en if ord(c) > 127}
    if extra:
        return "caracteres non-ASCII: " + "".join(sorted(extra))
    for k, v in FIXED.items():
        if re.search(r"(?<![A-Za-z])" + re.escape(k) + r"(?![A-Za-z])", en) \
                and v not in fr:
            return "terme du glossaire non respecte: %s -> %s" % (k, v)
    for name in INVARIABLES:
        if re.search(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", en) \
                and name not in fr:
            return "nom propre modifie: " + name
    return None


# ---------------------------------------------------------------- API LLM
def build_system_prompt():
    fixed = "\n".join("- %s => %s" % (k, v) for k, v in FIXED.items())
    ui = "\n".join("- %s => %s" % (k, v) for k, v in UI_VOCAB.items())
    inv = ", ".join(INVARIABLES)
    return """Tu es traducteur professionnel du jeu Ragnarok Online 3 (anglais vers francais).
On te donne un objet JSON {{"id": "texte anglais"}}. Reponds UNIQUEMENT par un objet JSON
{{"id": "texte francais"}} avec exactement les memes identifiants.

REGLES STRICTES
Ecris en francais SANS AUCUN ACCENT : e (pas e accentue), a (pas a accentue), c (pas c cedille), oe (pas oe lie),
guillemets droits ' uniquement.
Conserve a l'IDENTIQUE, au meme endroit et en meme nombre : ${{1}} ${{2}} @{{1}} ^{{1}} %s %d,
toutes les balises <color=...> </color> <#xxxxxx> <size=..> <u> </u> <sprite name="..."> <link=...>,
et les sequences \\n \\r (barre oblique + lettre) ainsi que les vrais retours a la ligne.
Les NOMS PROPRES du jeu restent en ANGLAIS, tels quels : noms de monstres, d'objets,
d'equipements, de competences, de cartes, de villes, de PNJ, de boss.
Si le texte entier n'est qu'un nom propre (court, majuscules de titre, sans verbe),
renvoie-le IDENTIQUE.
Noms propres invariables : {inv}.
Tout le reste (descriptions, interface, quetes, dialogues, messages systeme) est traduit
en francais naturel et concis (les textes d'interface doivent rester courts).
Remplace les crochets 【 】 par [ ].
Termes deja fixes dans le jeu (obligatoires) :
{fixed}
Vocabulaire d'interface :
{ui}
Ne rajoute aucune explication, aucun commentaire. Ne fusionne ni ne coupe les textes.""".format(inv=inv, fixed=fixed, ui=ui)


def call_api(key, model, system, texts, temperature=0.2, hint=None):
    payload = {str(i): t for i, t in texts}
    user = json.dumps(payload, ensure_ascii=False)
    if hint:
        user = hint + "\n" + user
    payload_req = {
        "model": model,
        "temperature": temperature,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
    }
    if CFG["json_mode"]:
        payload_req["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(CFG["base"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(payload_req).encode("utf-8"),
                                 headers=headers)
    wait = 5
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                data = json.loads(r.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", content, re.S)  # tolere du texte autour du JSON
            return json.loads(m.group(0) if m else content)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                print("  API %s, nouvelle tentative dans %ss" % (e.code, wait))
                time.sleep(wait)
                wait = min(wait * 2, 90)
                continue
            raise SystemExit("Erreur API %s : %s" % (e.code, e.read().decode("utf-8", "replace")[:300]))
        except (urllib.error.URLError, json.JSONDecodeError, KeyError) as e:
            print("  Erreur (%s), nouvelle tentative dans %ss" % (e, wait))
            time.sleep(wait)
            wait = min(wait * 2, 90)
    return {}


def mock_translate(texts):
    return {str(i): "FR " + t for i, t in texts}


# ------------------------------------------------------------- commandes
def cmd_prepare(a):
    os.makedirs(a.work, exist_ok=True)
    covered = {}
    for name in ("en_overrides_fr.tsv", "loc_en.tsv"):
        covered.update(load_tsv(os.path.join(a.repo, name)))
    for extra in a.also or []:
        covered.update(load_tsv(extra))
    with open(a.json, encoding="utf-8") as f:
        data = json.load(f)
    todo, seen = [], set()
    for k in sorted(data, key=lambda x: int(x)):
        s = data[k].get("_kDes", "")
        if s in seen:
            continue
        seen.add(s)
        if not needs_translation(s):
            continue
        if s in covered or esc(s) in covered:
            continue
        todo.append(s)
    with open(os.path.join(a.work, "todo.json"), "w", encoding="utf-8") as f:
        json.dump(todo, f, ensure_ascii=False)
    print("Textes uniques : %d | deja couverts ou ignores : %d | a traduire : %d (%d caracteres)"
          % (len(seen), len(seen) - len(todo), len(todo), sum(len(s) for s in todo)))
    print("Ecrit :", os.path.join(a.work, "todo.json"))


def save_one(en, fr, out_ok, out_same, n_ok, n_same):
    if fr == en:
        with open(out_same, "a", encoding="utf-8") as f:
            f.write(esc(en) + "\n")
        return n_ok, n_same + 1
    with open(out_ok, "a", encoding="utf-8") as f:
        f.write("%s\t%s\n" % (esc(en), esc(fr)))
    return n_ok + 1, n_same


def cmd_translate(a):
    CFG["base"] = a.base_url
    CFG["json_mode"] = not a.no_json
    key = os.environ.get(a.key_env, "")
    mock = os.environ.get("RO3_MOCK") == "1"
    local = "localhost" in a.base_url or "127.0.0.1" in a.base_url
    if not key and not mock and not local:
        raise SystemExit("Definissez la variable %s (cle API) ou utilisez un serveur local." % a.key_env)
    todo_path = os.path.join(a.work, "todo.json")
    if not os.path.exists(todo_path):
        raise SystemExit("Lancez d'abord la commande 'prepare'.")
    with open(todo_path, encoding="utf-8") as f:
        todo = json.load(f)
    out_ok = os.path.join(a.work, "translated.tsv")
    out_rej = os.path.join(a.work, "rejected.tsv")
    out_same = os.path.join(a.work, "identiques.txt")
    done = set()
    for p in (out_ok, out_rej):
        done.update(load_tsv(p).keys())
    if os.path.exists(out_same):
        with open(out_same, encoding="utf-8") as f:
            done.update(l.rstrip("\n") for l in f)
    if not os.path.exists(out_ok):
        with open(out_ok, "w", encoding="utf-8") as f:
            f.write("# en\tfr - genere par ro3_translate.py - sans accents\n")
    pending = [s for s in todo if esc(s) not in done]
    if a.limit:
        pending = pending[:a.limit]
    print("A traiter maintenant : %d textes" % len(pending))
    system = build_system_prompt()
    n_ok = n_rej = n_same = 0
    i = 0
    while i < len(pending):
        batch, chars = [], 0
        while i < len(pending) and len(batch) < a.batch and chars < a.max_chars:
            batch.append(pending[i]); chars += len(pending[i]); i += 1
        items = list(enumerate(batch))
        result = mock_translate(items) if mock else call_api(key, a.model, system, items)
        retry = []
        for idx, en in items:
            fr = result.get(str(idx))
            fr = strip_accents(fr) if isinstance(fr, str) else fr
            err = validate(en, fr)
            if err:
                retry.append((idx, en, err))
                continue
            n_ok, n_same = save_one(en, fr, out_ok, out_same, n_ok, n_same)
        for idx, en, err in retry:  # 2e chance, un par un
            fr = None
            for _ in range(2):
                hint = "Erreur precedente: %s. Respecte les regles strictement." % err
                r = (mock_translate([(0, en)]) if mock else
                     call_api(key, a.model, system, [(0, en)], temperature=0.0, hint=hint))
                fr = r.get("0")
                fr = strip_accents(fr) if isinstance(fr, str) else fr
                err = validate(en, fr)
                if not err:
                    break
            if err:
                with open(out_rej, "a", encoding="utf-8") as f:
                    f.write("%s\t%s\t# %s\n" % (esc(en), esc(fr) if isinstance(fr, str) else "", err))
                n_rej += 1
            else:
                n_ok, n_same = save_one(en, fr, out_ok, out_same, n_ok, n_same)
        print("  %d/%d traites (ok %d, identiques %d, refuses %d)"
              % (min(i, len(pending)), len(pending), n_ok, n_same, n_rej))
        if not mock:
            time.sleep(a.pause)
    print("Termine. Fichier :", out_ok)
    if n_rej:
        print("A traduire a la main :", out_rej)


def cmd_check(a):
    bad = 0
    n = 0
    with open(a.file, encoding="utf-8") as f:
        for no, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            n += 1
            if line.count("\t") != 1:
                print("L%d: pas exactement une tabulation" % no); bad += 1; continue
            k, v = line.split("\t")
            err = validate(k, v)
            if err:
                print("L%d: %s | %s" % (no, err, k[:60])); bad += 1
    print("%d lignes verifiees, %d problemes" % (n, bad))
    sys.exit(1 if bad else 0)


def cmd_merge(a):
    target = load_tsv(a.target)
    src = load_tsv(a.src)
    new = [(k, v) for k, v in src.items() if k not in target]
    if not new:
        print("Rien a ajouter.")
        return
    shutil.copyfile(a.target, a.target + ".bak")
    with open(a.target, "rb") as f:
        raw = f.read()
    with open(a.target, "a", encoding="utf-8", newline="\n") as f:
        if raw and not raw.endswith(b"\n"):
            f.write("\n")
        for k, v in new:
            f.write("%s\t%s\n" % (k, v))
    print("%d paires ajoutees a %s (sauvegarde : .bak)" % (len(new), a.target))


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("prepare")
    s.add_argument("--json", required=True, help="Localization_en.json")
    s.add_argument("--repo", required=True, help="dossier du depot ro3-fr")
    s.add_argument("--work", default="work")
    s.add_argument("--also", action="append", help="TSV supplementaire deja traduit (ex: en_overrides_v6a.tsv)")
    s.set_defaults(f=cmd_prepare)
    s = sub.add_parser("translate")
    s.add_argument("--work", default="work")
    s.add_argument("--limit", type=int, default=0, help="nombre max de textes (0 = tout)")
    s.add_argument("--batch", type=int, default=40)
    s.add_argument("--max-chars", dest="max_chars", type=int, default=5000)
    s.add_argument("--model", default=DEFAULT_MODEL)
    s.add_argument("--base-url", dest="base_url", default=DEFAULT_BASE,
                   help="URL de l'API compatible OpenAI (defaut: Mistral)")
    s.add_argument("--key-env", dest="key_env", default="MISTRAL_API_KEY",
                   help="nom de la variable d'environnement contenant la cle")
    s.add_argument("--no-json", dest="no_json", action="store_true",
                   help="desactive le mode JSON de l'API (si le service le refuse)")
    s.add_argument("--pause", type=float, default=1.0)
    s.set_defaults(f=cmd_translate)
    s = sub.add_parser("check")
    s.add_argument("--file", required=True)
    s.set_defaults(f=cmd_check)
    s = sub.add_parser("merge")
    s.add_argument("--target", required=True)
    s.add_argument("--src", required=True)
    s.set_defaults(f=cmd_merge)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
