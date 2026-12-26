# STAR Bus (Rennes) pour Home Assistant

Intégration personnalisée qui donne le prochain passage en temps réel d'une ligne de bus STAR (Rennes Métropole) à un arrêt, et la position du bus. Les données viennent de l'open data de la STAR (`data.explore.star.fr`, API Opendatasoft Explore v2.1).

## Fonctions

- Configuration dans l'interface : ligne, puis arrêt, puis direction. Une entrée par arrêt suivi.
- Un appel par cycle pour le prochain passage. Un deuxième appel (position) seulement si un numéro de bus est connu.
- Robustesse : si l'API ne répond pas, les entités passent à `unavailable` sans disparaître. Le journal reçoit une ligne à la panne et une ligne au retour. L'intervalle double à chaque échec (15 min au plus). Après un HTTP 429 (quota), l'intégration attend l'heure de remise à zéro donnée par l'API.
- Budget quotidien : l'intégration lit les en-têtes `X-RateLimit-*` de l'API. Quand les appels restants ne suffisent pas jusqu'à la remise à zéro, elle allonge l'intervalle pour les étaler. Le budget est partagé entre tous les arrêts qui utilisent la même clé (ou aucune clé), et 5 % restent en réserve.
- Pause de nuit (par défaut de 1 h à 5 h, réglable dans les options) : aucun appel, les capteurs valent `unknown`, reprise à la fin de la pause. Le budget ne compte que les heures hors pause.
- Une liste vide (aucun passage en temps réel) n'est pas une erreur : les capteurs valent `unknown`.
- Diagnostics : dernière URL, dernier code HTTP, dernière réponse (tronquée), âge de la donnée, intervalle courant. La clé API est masquée.

## Entités (exemple : C1, Domaine, Saint-Grégoire)

| Entité | Contenu |
| --- | --- |
| `sensor.star_c1_domaine_saint_gregoire_prochain_passage` | Horodatage du prochain départ (device_class `timestamp`). Attributs : `scheduled`, `delay_s`, `upcoming` (heures des 3 prochains départs) |
| `sensor.star_c1_domaine_saint_gregoire_heure_passage` | Heure locale `HH:MM` du prochain départ |
| `sensor.star_c1_domaine_saint_gregoire_attente` | Minutes avant le prochain départ (0 quand le bus est à l'arrêt) |
| `sensor.star_c1_domaine_saint_gregoire_passage_2` / `_passage_3` | Horodatage des deux départs suivants |
| `sensor.star_c1_domaine_saint_gregoire_retard` | Retard à cet arrêt, en secondes : départ prévu − départ théorique (négatif = en avance) |
| `binary_sensor.star_c1_domaine_saint_gregoire_perturbation` | Allumé quand une alerte trafic s'applique à la ligne maintenant. Attributs `current` et `announced` : titre, niveau, début, fin, description. Lu toutes les 10 min. |
| `image.star_c1_domaine_saint_gregoire_pictogramme` | Pictogramme officiel de la ligne. Lu une fois avec la clé (le fichier passe aussi par le quota), puis servi par Home Assistant |
| `sensor.star_c1_domaine_saint_gregoire_numero_bus` | Diagnostic : identifiant interne du véhicule (sert à trouver sa position ; ce n'est pas le numéro peint sur le bus, il peut être négatif) |
| `sensor.star_c1_domaine_saint_gregoire_ecart_horaire` | Écart du bus à son horaire, en secondes (champ `ecartsecondes` de l'API, tel que publié) |
| `sensor.star_c1_domaine_saint_gregoire_derniere_mise_a_jour` | Diagnostic : heure de la dernière réponse valide. Toujours disponible. Attributs : dernier code HTTP, dernière erreur, échecs consécutifs, prochain essai. |
| `device_tracker.star_c1_domaine_saint_gregoire_bus` | Position du bus (GPS). Attributs : `status` (En ligne, Haut-le-pied, Hors-service…) et `schedule_deviation_s` |

## Installation

1. HACS → Intégrations → menu ⋮ → Dépôts personnalisés : `https://github.com/yo1frenchtoast/ha-star-bus`, catégorie Intégration.
2. Installer « STAR Bus (Rennes) », puis redémarrer Home Assistant.
3. Paramètres → Appareils et services → Ajouter une intégration → STAR Bus.

Les listes du formulaire montrent seulement les lignes et arrêts qui ont des passages dans l'heure. Vous pouvez aussi saisir la valeur exacte (par exemple la nuit, ou quand l'API ne répond pas).

## Clé API (fortement conseillée)

Sans clé, deux quotas s'appliquent : 20 000 appels par jour pour votre adresse IP, et un quota anonyme commun à tous les utilisateurs du domaine (150 000 appels par jour). Ce quota commun est souvent épuisé en fin de journée par d'autres utilisateurs : l'API répond alors HTTP 429 (`errorcode` 10003) jusqu'à minuit UTC. Avec une clé, les appels comptent sur le quota du compte (2 000 000 par jour constatés en décembre 2026). Créez un compte sur https://data.explore.star.fr, générez une clé API dans votre profil, puis ajoutez-la dans les options de l'intégration.

## Développement

```sh
uv venv -p 3.14 .venv && uv pip install -p .venv -r requirements_test.txt
.venv/bin/python -m pytest
uvx ruff check . && uvx ruff format --check .
```

## Logo

Les images de `custom_components/star_bus/brand/` sont tirées du logo publié sur https://www.star.fr (fond rendu transparent, variantes claires et sombres). Le logo STAR est une marque de Rennes Métropole / Keolis Rennes. Cette intégration est un projet personnel, sans lien avec eux.
