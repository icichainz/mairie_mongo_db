# Benchmark PostgreSQL vs MongoDB — Mairie de Lomé

Comparaison **relationnel vs documentaire** sur 1 000 000 d'enregistrements, à partir des modèles
du backend (`DemandeReservation`, `ReservationMateriel`, `SuiviCles`, `Salle`).

## Contenu

| Fichier | Rôle |
|---------|------|
| `docker-compose.yml` | PostgreSQL 16 (port **5544**) + MongoDB 7 (port **27018**) |
| `mongodb_vs_postgresql.ipynb` | Le notebook : schéma, génération 1 M, benchmarks, métriques, graphiques |
| `build_notebook.py` | Script qui (re)génère le notebook |

## Démarrage

```bash
cd benchmark

# 1. Lancer les deux bases
docker compose up -d

# 2. Vérifier qu'elles sont prêtes (status « healthy »)
docker compose ps

# 3. Ouvrir le notebook
jupyter notebook mongodb_vs_postgresql.ipynb   # ou via VS Code
```

Puis exécuter les cellules dans l'ordre (`Run All`).

> 💡 **Essai rapide** : dans la cellule de paramètres, mets `N_RECORDS = 5_000` pour valider la
> chaîne en quelques secondes, avant de relancer à `1_000_000`.

## Connexions

| Base | Hôte | Identifiants |
|------|------|--------------|
| PostgreSQL | `localhost:5544` / db `mairie_bench` | `mairie` / `mairie2026` |
| MongoDB | `localhost:27018` (authSource `admin`) | `mairie` / `mairie2026` |

## Réinitialiser

```bash
docker compose down -v    # arrête et supprime les volumes (données effacées)
```

## Ce que le notebook mesure

1. **Chargement** — débit d'insertion (`COPY` vs `insert_many`) et durée
2. **Stockage** — taille sur disque des deux modèles
3. **Lecture d'un agrégat complet** — `JOIN` 4 tables vs `findOne` sur document imbriqué
4. **Indexation** — même requête avant/après index, avec `EXPLAIN` / `explain()`
5. **Agrégation** — CA par salle (`GROUP BY` vs *aggregation pipeline*)
6. **Synthèse** — tableau récapitulatif + graphiques comparatifs

> ⚠️ Les chiffres dépendent de la machine (CPU, disque SSD, RAM allouée à Docker). L'intérêt
> pédagogique est la **comparaison relative** entre les deux moteurs sur le même matériel.
