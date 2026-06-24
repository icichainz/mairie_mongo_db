#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Génère le notebook de comparaison PostgreSQL vs MongoDB (1 M enregistrements)."""
import nbformat as nbf

nb = nbf.v4.new_notebook()
cells = []
def md(src): cells.append(nbf.v4.new_markdown_cell(src))
def code(src): cells.append(nbf.v4.new_code_cell(src))

# ───────────────────────────────────────────────────────────── TITRE
md(r"""# 🏛️ PostgreSQL vs MongoDB — sur la base de la Mairie de Lomé

**Exposé ESGIS — bases de données NoSQL.** Ce notebook charge **1 000 000** d'enregistrements
dans PostgreSQL (modèle relationnel) **et** dans MongoDB (modèle documentaire), avec **les mêmes
données logiques**, puis mesure et compare les deux sur des opérations réelles de l'application.

Le domaine vient des modèles Django du backend (`DemandeReservation`, `ReservationMateriel`,
`SuiviCles`, `Salle`).

### Ce qu'on va observer (avec métriques chiffrées)
1. **Chargement** — débit d'insertion (enr./s) et durée
2. **Stockage** — taille sur disque des deux modèles
3. **Lecture d'un agrégat complet** — une demande + son matériel + son suivi clés
   (PostgreSQL : `JOIN` multi-tables · MongoDB : `findOne` sur document imbriqué)
4. **Indexation** — même requête **avant / après** index, avec `EXPLAIN`
5. **Agrégation** — chiffre d'affaires par salle (`GROUP BY` vs *aggregation pipeline*)
6. **Verdict** — quand chaque base gagne

> ⚙️ **Prérequis** : `docker compose up -d` dans le dossier `benchmark/` (voir `README.md`).""")

# ───────────────────────────────────────────────────────────── INSTALL
md("## 0. Dépendances & connexions")
code(r"""# Installe les dépendances Python si besoin (pymongo manque souvent)
import sys, subprocess
def ensure(pkg, imp=None):
    try:
        __import__(imp or pkg)
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", pkg], check=True)
for pkg, imp in [("pymongo","pymongo"), ("psycopg2-binary","psycopg2"),
                 ("faker","faker"), ("pandas","pandas"), ("matplotlib","matplotlib")]:
    ensure(pkg, imp)
print("Dépendances OK")""")

code(r"""import time, random, io, statistics
from datetime import datetime, timedelta
import psycopg2, psycopg2.extras
from pymongo import MongoClient, ASCENDING
import pandas as pd
import matplotlib.pyplot as plt

# ── Paramètres (mets N_RECORDS = 5_000 pour un essai rapide) ──
N_RECORDS = 1_000_000
BATCH     = 50_000
SEED      = 42
PG_DSN    = "host=localhost port=5544 dbname=mairie_bench user=mairie password=mairie2026"
MONGO_URI = "mongodb://mairie:mairie2026@localhost:27018/?authSource=admin"

random.seed(SEED)
metrics = {}   # collecte de toutes les mesures pour la synthèse finale

# ── Connexions ──
pg  = psycopg2.connect(PG_DSN); pg.autocommit = True
cur = pg.cursor()
mc  = MongoClient(MONGO_URI)
mdb = mc["mairie_bench"]
cur.execute("SELECT version();")
print("PostgreSQL :", cur.fetchone()[0].split(",")[0])
print("MongoDB    :", mc.server_info()["version"])
print(f"Objectif   : {N_RECORDS:,} demandes par base".replace(",", " "))""")

# ───────────────────────────────────────────────────────────── DONNÉES DE RÉFÉRENCE
md(r"""## 1. Données de référence (inspirées du `seed.py` du backend)

50 salles, une liste d'appareils et de manifestations. Les **salles sont partagées** : en relationnel
elles vivent dans leur table ; en documentaire on stocke `salle_id` (référence) **et** un petit
instantané du nom (dénormalisation contrôlée) pour éviter une jointure à la lecture.""")
code(r"""noms_salles = [
    "Salle des Fêtes de Tokoin", "Salle Municipale de Bè", "Centre Culturel d'Adidogomé",
    "Salle de Conférence Agbalépédogan", "Espace Communautaire de Djidjolé",
    "Salle Polyvalente de Nyékonakpoè", "Salle des Mariages de Kégué",
    "Centre de Réunion de Agoè", "Salle Omnisports de Cacavéli", "Espace Civique de Hédzranawoé",
]
adresses = [
    "Rue des Palmiers, Tokoin", "Avenue du 13 Janvier, Bè", "Carrefour Agbalépédogan",
    "Boulevard du Mono, Adidogomé", "Rue de la Paix, Djidjolé",
    "Avenue de la Libération, Nyékonakpoè", "Rue des Flamboyants, Kégué",
    "Boulevard Circulaire, Agoè", "Rue du Lac, Cacavéli", "Avenue Sarakawa, Hédzranawoé",
]
appareils = ["Vidéo projecteur", "Système de sonorisation", "Réfrigérateur", "Climatiseur",
             "Tableau blanc", "Microphone sans fil", "Écran de projection", "Table de mixage",
             "Générateur", "Chaises supplémentaires"]
manifestations = ["Mariage", "Baptême", "Conférence", "Formation", "Réunion communautaire",
                  "Anniversaire", "Assemblée générale", "Séminaire", "Concert", "Exposition",
                  "Fête de quartier", "Atelier", "Soirée caritative", "Forum", "Cérémonie"]
statuts = ["en_attente", "acceptee", "acceptee", "acceptee", "refusee"]  # ~60% acceptées
types   = ["particulier", "organisation"]

SALLES = []
for i in range(50):
    cap_min = random.randint(10, 50)
    cap_max = random.randint(cap_min + 20, cap_min + 450)
    payante = random.random() < 0.6
    SALLES.append({
        "id": i + 1,
        "nom": noms_salles[i % len(noms_salles)] + (f" {i+1}" if i >= len(noms_salles) else ""),
        "adresse": adresses[i % len(adresses)],
        "capacite_min": cap_min, "capacite_max": cap_max,
        "est_payante": payante,
        "prix_heure": float(round(random.uniform(5000, 50000), 0)) if payante else None,
    })

# Pool de noms/emails réalistes (généré une fois — éviter Faker par ligne sur 1 M)
from faker import Faker
fake = Faker("fr_FR")
Faker.seed(SEED)
POOL = 8000
NAMES  = [fake.name() for _ in range(POOL)]
EMAILS = [fake.email() for _ in range(POOL)]
NOW = datetime(2026, 6, 24)
print(f"{len(SALLES)} salles, {len(NAMES)} noms en pool")""")

# ───────────────────────────────────────────────────────────── SCHÉMA PG
md(r"""## 2. Schéma relationnel PostgreSQL (3ᵉ forme normale)

Comme dans le backend : la demande, son matériel et son suivi de clés sont **3 tables distinctes**
reliées par clés étrangères. Lire une demande complète obligera donc à des **jointures**.""")
code(r"""DDL = '''
DROP TABLE IF EXISTS reservation_materiel, suivi_cles, demande_reservation, salle CASCADE;

CREATE TABLE salle (
    id            INT PRIMARY KEY,
    nom           VARCHAR(120) NOT NULL,
    adresse       VARCHAR(255),
    capacite_min  INT, capacite_max INT,
    est_payante   BOOLEAN, prix_heure NUMERIC(10,2)
);

CREATE TABLE demande_reservation (
    id                BIGINT PRIMARY KEY,
    salle_id          INT REFERENCES salle(id),
    demandeur_nom     VARCHAR(150),
    demandeur_email   VARCHAR(150),
    type_demandeur    VARCHAR(20),
    nom_manifestation VARCHAR(200),
    nb_personnes      INT,
    date_debut        TIMESTAMPTZ,
    date_fin          TIMESTAMPTZ,
    statut            VARCHAR(20),
    raison_refus      TEXT,
    prix_total        NUMERIC(12,2),
    date_soumission   TIMESTAMPTZ
);

CREATE TABLE reservation_materiel (
    id           BIGSERIAL PRIMARY KEY,
    demande_id   BIGINT REFERENCES demande_reservation(id),
    appareil_nom VARCHAR(100),
    statut       VARCHAR(20)
);

CREATE TABLE suivi_cles (
    demande_id        BIGINT PRIMARY KEY REFERENCES demande_reservation(id),
    paiement_effectue BOOLEAN,
    montant_paye      NUMERIC(12,2),
    cles_rendues      BOOLEAN,
    rappel_envoye     BOOLEAN
);
'''
cur.execute(DDL)

# Insertion des 50 salles
psycopg2.extras.execute_values(cur,
    "INSERT INTO salle (id,nom,adresse,capacite_min,capacite_max,est_payante,prix_heure) VALUES %s",
    [(s["id"], s["nom"], s["adresse"], s["capacite_min"], s["capacite_max"],
      s["est_payante"], s["prix_heure"]) for s in SALLES])
print("Schéma PostgreSQL créé + 50 salles insérées")""")

# ───────────────────────────────────────────────────────────── MODELE MONGO
md(r"""## 3. Modèle documentaire MongoDB

Une demande = **un seul document** qui *imbrique* `materiels[]` et `suivi_cles{}`, et *référence*
la salle (`salle_id`) tout en gardant un instantané `salle_nom`. On prépare juste la collection
(pas de schéma figé — c'est tout l'intérêt).""")
code(r"""mdb.drop_collection("demandes")
demandes = mdb["demandes"]
# (les index seront créés plus tard, pour mesurer leur impact)
print("Collection 'demandes' prête")""")

# ───────────────────────────────────────────────────────────── GENERATION
md(r"""## 4. Génération + chargement de 1 000 000 d'enregistrements

On génère par lots de 50 000. Chaque lot produit **les mêmes données** pour les deux bases :
- **MongoDB** : `insert_many` de documents imbriqués
- **PostgreSQL** : `COPY` (le chemin d'insertion massive le plus rapide) vers les 3 tables

> `COPY` et `insert_many` sont les méthodes *idiomatiques* de chargement en masse de chaque
> moteur : la comparaison de débit est donc honnête.""")
code(r"""def pgval(v):
    if v is None: return r"\N"
    if isinstance(v, bool): return "t" if v else "f"
    return str(v).replace("\\", "\\\\").replace("\t", " ").replace("\n", " ").replace("\r", " ")

def build_batch(start_id, n):
    docs, d_lines, m_lines, s_lines = [], [], [], []
    for k in range(n):
        did = start_id + k
        s = SALLES[random.randrange(50)]
        typ = types[random.randrange(2)]
        statut = statuts[random.randrange(5)]
        debut = NOW - timedelta(days=random.randint(0, 730), hours=random.randint(8, 18))
        duree = random.randint(2, 8)
        fin = debut + timedelta(hours=duree)
        nbp = random.randint(s["capacite_min"], s["capacite_max"])
        prix = round(s["prix_heure"] * duree, 2) if (s["est_payante"] and typ == "particulier" and s["prix_heure"]) else 0.0
        nom = NAMES[random.randrange(POOL)]
        email = EMAILS[random.randrange(POOL)]
        refus = "Salle déjà réservée sur le créneau." if statut == "refusee" else None
        soum = debut - timedelta(days=random.randint(1, 30))

        # matériels (60% des demandes, 1 à 3)
        mats = []
        if random.random() < 0.6:
            for nm in random.sample(appareils, random.randint(1, 3)):
                st = "annule" if statut == "refusee" else "confirme"
                mats.append({"nom": nm, "statut": st})
                m_lines.append(f"{did}\t{pgval(nm)}\t{st}\n")

        # suivi clés (seulement si acceptée)
        suivi = None
        if statut == "acceptee":
            rendues = random.choice([True, True, True, False, None])
            paye = random.random() < 0.9
            suivi = {"paiement_effectue": paye, "montant_paye": prix,
                     "cles_rendues": rendues, "rappel_envoye": rendues is False}
            s_lines.append(f"{did}\t{'t' if paye else 'f'}\t{prix}\t{pgval(rendues)}\t{'t' if rendues is False else 'f'}\n")

        # Document Mongo (imbriqué)
        docs.append({
            "_id": did, "salle_id": s["id"], "salle_nom": s["nom"],
            "demandeur": {"nom": nom, "email": email, "type": typ},
            "nom_manifestation": manifestations[random.randrange(len(manifestations))],
            "nb_personnes": nbp, "date_debut": debut, "date_fin": fin,
            "statut": statut, "raison_refus": refus, "prix_total": prix,
            "date_soumission": soum, "materiels": mats, "suivi_cles": suivi,
        })
        # Ligne PG (table demande)
        d_lines.append("\t".join(pgval(x) for x in [
            did, s["id"], nom, email, typ, docs[-1]["nom_manifestation"], nbp,
            debut.isoformat(), fin.isoformat(), statut, refus, prix, soum.isoformat()
        ]) + "\n")
    return docs, d_lines, m_lines, s_lines

DCOLS = "id,salle_id,demandeur_nom,demandeur_email,type_demandeur,nom_manifestation,nb_personnes,date_debut,date_fin,statut,raison_refus,prix_total,date_soumission"

t_pg = t_mongo = 0.0
done = 0
for start in range(1, N_RECORDS + 1, BATCH):
    n = min(BATCH, N_RECORDS - start + 1)
    docs, d_lines, m_lines, s_lines = build_batch(start, n)

    # → MongoDB
    t0 = time.perf_counter()
    demandes.insert_many(docs, ordered=False)
    t_mongo += time.perf_counter() - t0

    # → PostgreSQL (COPY sur les 3 tables)
    t0 = time.perf_counter()
    cur.copy_expert(f"COPY demande_reservation ({DCOLS}) FROM STDIN", io.StringIO("".join(d_lines)))
    if m_lines:
        cur.copy_expert("COPY reservation_materiel (demande_id,appareil_nom,statut) FROM STDIN", io.StringIO("".join(m_lines)))
    if s_lines:
        cur.copy_expert("COPY suivi_cles (demande_id,paiement_effectue,montant_paye,cles_rendues,rappel_envoye) FROM STDIN", io.StringIO("".join(s_lines)))
    t_pg += time.perf_counter() - t0

    done += n
    print(f"  {done:>9,} / {N_RECORDS:,}".replace(",", " "), end="\r")

metrics["chargement_pg_s"]    = round(t_pg, 1)
metrics["chargement_mongo_s"] = round(t_mongo, 1)
metrics["debit_pg"]    = int(N_RECORDS / t_pg)
metrics["debit_mongo"] = int(N_RECORDS / t_mongo)
print(f"\n✅ PostgreSQL : {t_pg:6.1f}s  ({metrics['debit_pg']:,} enr/s)".replace(",", " "))
print(f"✅ MongoDB    : {t_mongo:6.1f}s  ({metrics['debit_mongo']:,} enr/s)".replace(",", " "))""")

code(r"""# Vérification des volumes chargés
cur.execute("SELECT count(*) FROM demande_reservation");      n_pg = cur.fetchone()[0]
cur.execute("SELECT count(*) FROM reservation_materiel");     n_mat = cur.fetchone()[0]
cur.execute("SELECT count(*) FROM suivi_cles");               n_suivi = cur.fetchone()[0]
n_mongo = demandes.estimated_document_count()
print(f"PG  demandes={n_pg:,}  materiels={n_mat:,}  suivi={n_suivi:,}".replace(",", " "))
print(f"Mongo demandes={n_mongo:,}".replace(",", " "))""")

# ───────────────────────────────────────────────────────────── STOCKAGE
md(r"""## 5. Métrique : taille sur disque

Le modèle imbriqué de Mongo duplique des champs (ex. `salle_nom`) et stocke du BSON ;
le relationnel normalise mais paie le coût des index de clés étrangères et de plusieurs tables.""")
code(r"""cur.execute('''SELECT pg_total_relation_size('demande_reservation')
                    + pg_total_relation_size('reservation_materiel')
                    + pg_total_relation_size('suivi_cles')
                    + pg_total_relation_size('salle')''')
pg_bytes = cur.fetchone()[0]
st = mdb.command("collStats", "demandes")
mongo_storage = st["storageSize"] + st.get("totalIndexSize", 0)   # sur disque (compressé)
mongo_data    = st["size"]                                        # BSON non compressé

metrics["taille_pg_mo"]        = round(pg_bytes / 1e6, 1)
metrics["taille_mongo_mo"]     = round(mongo_storage / 1e6, 1)
metrics["taille_mongo_data_mo"]= round(mongo_data / 1e6, 1)
metrics["mongo_avgObj_o"]      = int(st["avgObjSize"])
print(f"PostgreSQL (4 tables + index)      : {metrics['taille_pg_mo']:>8} Mo")
print(f"MongoDB    (disque, compressé)     : {metrics['taille_mongo_mo']:>8} Mo")
print(f"MongoDB    (BSON non compressé)    : {metrics['taille_mongo_data_mo']:>8} Mo")
print(f"Taille moyenne d'un document       : {metrics['mongo_avgObj_o']} octets")""")

# ───────────────────────────────────────────────────────────── HELPER BENCH
md(r"""## 6. Outil de mesure

`bench()` chauffe le cache puis prend la **médiane** de plusieurs exécutions (plus robuste que la
moyenne face aux à-coups du système).""")
code(r"""def bench(fn, repeats=7, warmup=2):
    for _ in range(warmup): fn()
    ts = []
    for _ in range(repeats):
        t = time.perf_counter(); fn(); ts.append((time.perf_counter() - t) * 1000)
    return round(statistics.median(ts), 2)   # millisecondes

# Échantillon d'ids/salles existants pour des requêtes réalistes
SAMPLE_IDS    = [random.randint(1, N_RECORDS) for _ in range(200)]
SAMPLE_SALLES = [s["id"] for s in SALLES]
print("Helper prêt")""")

# ───────────────────────────────────────────────────────────── CONCEPT 1 : agrégat complet
md(r"""## 7. Concept clé : lire un **agrégat complet** (demande + matériel + suivi)

C'est l'écran « détail d'une demande » de l'appli mairie.
- **PostgreSQL** doit recoller 4 tables (`JOIN` + sous-requêtes `json_agg`).
- **MongoDB** lit **un seul document** déjà complet → `findOne`.

C'est le scénario où le modèle documentaire est censé briller.""")
code(r"""PG_FULL = '''
SELECT d.*, s.nom AS salle_nom,
  (SELECT json_agg(json_build_object('nom', rm.appareil_nom, 'statut', rm.statut))
     FROM reservation_materiel rm WHERE rm.demande_id = d.id) AS materiels,
  row_to_json(sc.*) AS suivi
FROM demande_reservation d
JOIN salle s        ON s.id = d.salle_id
LEFT JOIN suivi_cles sc ON sc.demande_id = d.id
WHERE d.id = %s'''

def pg_full():
    cur.execute(PG_FULL, (random.choice(SAMPLE_IDS),)); cur.fetchall()

def mongo_full():
    demandes.find_one({"_id": random.choice(SAMPLE_IDS)})

metrics["lecture_agregat_pg_ms"]    = bench(pg_full)
metrics["lecture_agregat_mongo_ms"] = bench(mongo_full)
print(f"Agrégat complet — PostgreSQL : {metrics['lecture_agregat_pg_ms']:>7} ms  (JOIN 4 tables)")
print(f"Agrégat complet — MongoDB    : {metrics['lecture_agregat_mongo_ms']:>7} ms  (findOne)")""")

# ───────────────────────────────────────────────────────────── CONCEPT 2 : INDEX
md(r"""## 8. Concept clé : l'**indexation** (avant / après)

Requête métier : *« combien de demandes acceptées pour la salle X sur une période ? »*
On la mesure **sans index** (parcours complet) puis **avec un index composé** `(salle_id, statut, date_debut)`.
`EXPLAIN` montre le passage de *Seq Scan / COLLSCAN* à *Index Scan / IXSCAN*.""")
code(r"""d1 = NOW - timedelta(days=365)
d2 = NOW

def pg_filter():
    cur.execute('''SELECT count(*) FROM demande_reservation
                   WHERE salle_id=%s AND statut='acceptee'
                     AND date_debut >= %s AND date_debut < %s''',
                (random.choice(SAMPLE_SALLES), d1, d2)); cur.fetchall()

def mongo_filter():
    demandes.count_documents({"salle_id": random.choice(SAMPLE_SALLES), "statut": "acceptee",
                              "date_debut": {"$gte": d1, "$lt": d2}})

# --- SANS index ---
metrics["filtre_pg_sansidx_ms"]    = bench(pg_filter, repeats=3)
metrics["filtre_mongo_sansidx_ms"] = bench(mongo_filter, repeats=3)

# --- création des index (et mesure du temps de construction) ---
t0 = time.perf_counter()
cur.execute("CREATE INDEX idx_dr_salle_statut_date ON demande_reservation (salle_id, statut, date_debut)")
metrics["build_index_pg_s"] = round(time.perf_counter() - t0, 2)

t0 = time.perf_counter()
demandes.create_index([("salle_id", ASCENDING), ("statut", ASCENDING), ("date_debut", ASCENDING)])
metrics["build_index_mongo_s"] = round(time.perf_counter() - t0, 2)

# --- AVEC index ---
metrics["filtre_pg_avecidx_ms"]    = bench(pg_filter)
metrics["filtre_mongo_avecidx_ms"] = bench(mongo_filter)

print("Requête filtrée (salle + statut + période)")
print(f"  PostgreSQL : {metrics['filtre_pg_sansidx_ms']:>8} ms  →  {metrics['filtre_pg_avecidx_ms']:>7} ms après index")
print(f"  MongoDB    : {metrics['filtre_mongo_sansidx_ms']:>8} ms  →  {metrics['filtre_mongo_avecidx_ms']:>7} ms après index")
print(f"  Construction index — PG {metrics['build_index_pg_s']}s · Mongo {metrics['build_index_mongo_s']}s")""")

code(r"""# EXPLAIN : prouver l'utilisation de l'index
sid = random.choice(SAMPLE_SALLES)
print("──── PostgreSQL : EXPLAIN ANALYZE ────")
cur.execute('''EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
               SELECT count(*) FROM demande_reservation
               WHERE salle_id=%s AND statut='acceptee' AND date_debut>=%s AND date_debut<%s''',
            (sid, d1, d2))
for row in cur.fetchall(): print(" ", row[0])

print("\n──── MongoDB : explain (executionStats) ────")
ex = demandes.find({"salle_id": sid, "statut": "acceptee",
                    "date_debut": {"$gte": d1, "$lt": d2}}).explain()
win = ex["queryPlanner"]["winningPlan"]
stats = ex["executionStats"]
def stage_name(p): return p.get("stage") or p.get("inputStage", {}).get("stage")
print("  Étape gagnante      :", stage_name(win), "->", win.get("inputStage", {}).get("stage", ""))
print("  Documents examinés  :", stats["totalDocsExamined"])
print("  Clés d'index lues   :", stats["totalKeysExamined"])
print("  Résultats renvoyés  :", stats["nReturned"])""")

# ───────────────────────────────────────────────────────────── CONCEPT 3 : AGGREGATION
md(r"""## 9. Concept clé : l'**agrégation** (chiffre d'affaires par salle)

Le tableau de bord de la mairie : CA et nombre de demandes acceptées, par salle, top 10.
- **PostgreSQL** : `GROUP BY` + `JOIN` sur `salle`.
- **MongoDB** : *aggregation pipeline* `$match → $group → $sort → $limit`.""")
code(r"""def pg_agg():
    cur.execute('''SELECT s.nom, count(*) AS total, sum(d.prix_total) AS ca
                   FROM demande_reservation d JOIN salle s ON s.id=d.salle_id
                   WHERE d.statut='acceptee'
                   GROUP BY s.nom ORDER BY ca DESC LIMIT 10'''); cur.fetchall()

PIPELINE = [
    {"$match": {"statut": "acceptee"}},
    {"$group": {"_id": "$salle_nom", "total": {"$sum": 1}, "ca": {"$sum": "$prix_total"}}},
    {"$sort": {"ca": -1}}, {"$limit": 10},
]
def mongo_agg():
    list(demandes.aggregate(PIPELINE))

metrics["agregation_pg_ms"]    = bench(pg_agg, repeats=5)
metrics["agregation_mongo_ms"] = bench(mongo_agg, repeats=5)
print(f"Agrégation CA/salle — PostgreSQL : {metrics['agregation_pg_ms']:>8} ms")
print(f"Agrégation CA/salle — MongoDB    : {metrics['agregation_mongo_ms']:>8} ms")

# Aperçu du résultat (identique sur les deux bases)
print("\nTop 5 salles par chiffre d'affaires (MongoDB) :")
for r in list(demandes.aggregate(PIPELINE))[:5]:
    print(f"  {r['_id'][:34]:35} {r['total']:>6} demandes   {int(r['ca']):>12,} FCFA".replace(",", " "))""")

# ───────────────────────────────────────────────────────────── SYNTHESE + GRAPHIQUES
md(r"""## 10. Synthèse des métriques & graphiques""")
code(r"""df = pd.DataFrame([
    ("Chargement 1 M (s)",            metrics["chargement_pg_s"],        metrics["chargement_mongo_s"],   "bas = mieux"),
    ("Débit insertion (enr/s)",       metrics["debit_pg"],               metrics["debit_mongo"],          "haut = mieux"),
    ("Taille sur disque (Mo)",        metrics["taille_pg_mo"],           metrics["taille_mongo_mo"],      "bas = mieux"),
    ("Lecture agrégat complet (ms)",  metrics["lecture_agregat_pg_ms"],  metrics["lecture_agregat_mongo_ms"], "bas = mieux"),
    ("Filtre sans index (ms)",        metrics["filtre_pg_sansidx_ms"],   metrics["filtre_mongo_sansidx_ms"],  "bas = mieux"),
    ("Filtre avec index (ms)",        metrics["filtre_pg_avecidx_ms"],   metrics["filtre_mongo_avecidx_ms"],  "bas = mieux"),
    ("Agrégation CA/salle (ms)",      metrics["agregation_pg_ms"],       metrics["agregation_mongo_ms"],  "bas = mieux"),
], columns=["Métrique", "PostgreSQL", "MongoDB", "Sens"])
df""")

code(r"""# Graphiques comparatifs
fig, axes = plt.subplots(2, 2, figsize=(13, 9))
fig.suptitle("PostgreSQL vs MongoDB — 1 000 000 de demandes (Mairie de Lomé)", fontsize=14, weight="bold")
PG_C, MO_C = "#336791", "#13AA52"

def barpair(ax, title, pg_v, mo_v, unit):
    bars = ax.bar(["PostgreSQL", "MongoDB"], [pg_v, mo_v], color=[PG_C, MO_C])
    ax.set_title(title, fontsize=11); ax.set_ylabel(unit)
    for b, v in zip(bars, [pg_v, mo_v]):
        ax.text(b.get_x() + b.get_width()/2, v, f"{v:,.0f}".replace(",", " "),
                ha="center", va="bottom", fontsize=10)

barpair(axes[0,0], "Lecture d'un agrégat complet", metrics["lecture_agregat_pg_ms"], metrics["lecture_agregat_mongo_ms"], "ms (bas = mieux)")
barpair(axes[0,1], "Taille sur disque",            metrics["taille_pg_mo"],          metrics["taille_mongo_mo"],          "Mo (bas = mieux)")
barpair(axes[1,0], "Débit d'insertion",            metrics["debit_pg"],              metrics["debit_mongo"],              "enr/s (haut = mieux)")
barpair(axes[1,1], "Agrégation CA par salle",      metrics["agregation_pg_ms"],      metrics["agregation_mongo_ms"],      "ms (bas = mieux)")
plt.tight_layout(); plt.show()

# Impact de l'index (échelle log car l'écart est énorme)
fig2, ax = plt.subplots(figsize=(9, 4.5))
x = range(2); w = 0.35
ax.bar([i - w/2 for i in x], [metrics["filtre_pg_sansidx_ms"], metrics["filtre_mongo_sansidx_ms"]], w, label="Sans index", color="#C0504D")
ax.bar([i + w/2 for i in x], [metrics["filtre_pg_avecidx_ms"], metrics["filtre_mongo_avecidx_ms"]], w, label="Avec index", color="#4F9D69")
ax.set_xticks(list(x)); ax.set_xticklabels(["PostgreSQL", "MongoDB"]); ax.set_yscale("log")
ax.set_ylabel("ms — échelle log"); ax.set_title("Impact de l'index sur la requête filtrée"); ax.legend()
plt.tight_layout(); plt.show()""")

# ───────────────────────────────────────────────────────────── EXPLICATIONS / VERDICT
md(r"""## 11. Lecture des résultats — les concepts illustrés

**1. Embedding vs référence (modélisation).** Lire une demande complète est typiquement **bien plus
rapide en MongoDB** (`findOne` sur un document imbriqué) qu'en PostgreSQL (recoller 4 tables). C'est
le cœur du modèle documentaire : *« on stocke ensemble ce qu'on lit ensemble »*.

**2. Indexation.** Sans index, les deux moteurs font un **parcours complet** de 1 M de lignes/docs
(lent). Avec l'index composé, on passe à un *Index Scan / IXSCAN* : `EXPLAIN` montre que seuls
quelques documents sont examinés. **La leçon vaut pour les deux bases** : un bon index change tout.

**3. Agrégation.** Les deux savent agréger côté serveur. Le `GROUP BY` de PostgreSQL est très mature ;
le *pipeline* de MongoDB est très expressif. Les performances se tiennent souvent — l'avantage va à
celui dont le **modèle de données colle à la requête**.

**4. Stockage.** MongoDB tend à occuper **plus de place** (BSON + champs dénormalisés comme
`salle_nom`), PostgreSQL est plus compact mais multiplie les tables et leurs index.

**5. Ce que ce bench ne montre pas (et qui compte).**
- **Transactions / cohérence** : empêcher deux réservations sur le même créneau, facturer juste →
  PostgreSQL et son ACID multi-tables restent une valeur sûre.
- **Requêtes ad-hoc imprévues** (reporting croisé) : le SQL relationnel est imbattable.
- **Écritures dénormalisées** : changer un nom de salle dupliqué dans 1 M de documents coûte cher
  en Mongo (un seul `UPDATE` en relationnel).

> **Verdict pour la mairie.** Le détail d'une demande et les tableaux de bord aiment MongoDB ;
> le cœur transactionnel (anti-double-réservation, paiements) reste plus sûr en PostgreSQL.
> Beaucoup de systèmes réels combinent les deux (*persistance polyglotte*).""")

code(r"""# Nettoyage des connexions (laisse les données en place pour réexploration)
cur.close(); pg.close(); mc.close()
print("Connexions fermées. `docker compose down -v` pour tout réinitialiser.")""")

nb["cells"] = cells
nb["metadata"] = {
    "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
    "language_info": {"name": "python", "version": "3.12"},
}
out = "/Users/climate/development/Workspace/mairie-reservation-esgis/benchmark/mongodb_vs_postgresql.ipynb"
with open(out, "w", encoding="utf-8") as f:
    nbf.write(nb, f)
print("OK ->", out, "| cellules:", len(cells))
